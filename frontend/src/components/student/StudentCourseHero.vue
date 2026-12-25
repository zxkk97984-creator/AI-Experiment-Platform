<script setup>
// StudentCourseHero：课程详情顶部编辑式页头（S03–S12）。
// 白色画布、衬线主标题、克制的授课班/教师/章节元信息与右侧主操作，无厚重卡片边框与渐变。
// 仅当后端显式允许自助加入（canEnroll === true）时展示选课按钮。

import { computed, ref, watch } from 'vue'
import SafeHtml from '../common/SafeHtml.vue'
import AppIcon from '../ui/AppIcon.vue'
import UiProgress from '../ui/UiProgress.vue'
import WsSelect from '../workspace/WsSelect.vue'
import { getCourseCoverUrl } from '../../utils/courseCover.js'
import { courseOfferingLabel } from '../../utils/courseOffering.js'
import { renderMarkdown } from '../../utils/markdown.js'
import { clampProgress } from '../../utils/studentUi.js'

const props = defineProps({
  course: { type: Object, required: true },
  progress: { type: Number, default: null },
  progressKnown: { type: Boolean, default: true },
  totalLessons: { type: Number, default: 0 },
  completedLessons: { type: Number, default: 0 },
  totalChapters: { type: Number, default: 0 },
  enrolled: { type: Boolean, default: false },
  canEnroll: { type: Boolean, default: false },
  enrolling: { type: Boolean, default: false },
  showCover: { type: Boolean, default: true },
  showProgress: { type: Boolean, default: true },
  showCatalog: { type: Boolean, default: true },
  offerings: { type: Array, default: () => [] },
  selectedOfferingId: { type: [String, Number], default: '' },
  heading: { type: String, default: '' },
})

const emit = defineEmits(['continue', 'enroll', 'back', 'catalog', 'select-offering'])

const hasKnownProgress = computed(() => props.progressKnown && props.progress != null && Number.isFinite(Number(props.progress)))
const safeProgress = computed(() => (hasKnownProgress.value ? clampProgress(props.progress) : 0))

const coverUrl = computed(() => getCourseCoverUrl(props.course))
const descriptionHtml = computed(() => renderMarkdown(props.course?.description))
const courseOfferings = computed(() => props.course?.course_offerings || [])
const offeringLabels = computed(() => courseOfferings.value.map(item => {
  const base = courseOfferingLabel(item)
  const code = String(item?.code || '').trim()
  return code && !base.includes(code) ? `${base} · ${code}` : base
}))

const offeringOptions = computed(() => (props.offerings || []).map(item => {
  const label = courseOfferingLabel(item)
  const code = String(item?.code || '').trim()
  const suffix = item?.read_only || item?.term_status === 'closed' ? '只读' : ''
  return {
    value: String(item.id),
    label: label || `教学班 #${item.id}`,
    hint: [code, suffix].filter(Boolean).join(' · '),
  }
}))

const coverFailed = ref(false)
watch(() => props.course?.cover, () => { coverFailed.value = false })

function onOfferingChange(value) {
  if (value != null && value !== '') emit('select-offering', String(value))
}
</script>

<template>
  <section class="course-hero">
    <nav class="hero-breadcrumb" aria-label="面包屑导航">
      <button type="button" class="breadcrumb-link" @click="$emit('back')">我的课程</button>
      <AppIcon name="chevron-right" :size="13" aria-hidden="true" />
      <span class="breadcrumb-current">{{ course.title }}</span>
    </nav>

    <div class="hero-body">
      <div v-if="showCover" class="hero-cover">
        <img
          v-if="coverUrl && !coverFailed"
          class="hero-cover__img"
          :src="coverUrl"
          :alt="`${course.title}课程封面`"
          @error="coverFailed = true"
        />
        <AppIcon v-else name="image" :size="22" aria-hidden="true" />
      </div>

      <div class="hero-main">
        <div class="hero-identity">
          <h1 class="hero-title">{{ heading || course.title }}</h1>
          <SafeHtml v-if="descriptionHtml" class="hero-desc" :html="descriptionHtml" />
        </div>

        <div class="hero-meta">
          <span
            v-for="(label, index) in offeringLabels"
            :key="courseOfferings[index]?.id ?? index"
            class="hero-chip"
          >
            {{ label }}
          </span>
          <span v-if="!courseOfferings.length" class="hero-chip">
            {{ enrolled ? '课程教学班待管理员安排' : (course.term_name || course.academic_term?.name || '课程教学班待管理员安排') }}
          </span>
          <template v-if="enrolled">
            <span class="hero-sep" aria-hidden="true">|</span>
            <span class="hero-chip is-plain">{{ totalChapters }} 章节</span>
            <span class="hero-chip is-plain">{{ totalLessons }} 课时</span>
          </template>
          <span v-if="courseOfferings.some(o => o.read_only || o.term_status === 'closed')" class="ws-badge is-warning">
            已结束 · 只读
          </span>
        </div>

        <div v-if="enrolled && showProgress" class="hero-progress">
          <template v-if="hasKnownProgress">
            <span class="hero-progress-text ws-mono">
              已学 {{ safeProgress }}% · {{ completedLessons }} / {{ totalLessons }} 课时
            </span>
            <div class="hero-progress-bar">
              <UiProgress :value="safeProgress" />
            </div>
          </template>
          <span v-else class="hero-progress-text is-unknown">进度未知 · —</span>
        </div>
      </div>

      <div class="hero-cta">
        <WsSelect
          v-if="enrolled && offeringOptions.length > 1"
          :model-value="String(selectedOfferingId || '')"
          :options="offeringOptions"
          aria-label="切换教学班"
          placeholder="切换教学班"
          align="right"
          :min-width="220"
          class="hero-offering-select"
          @change="onOfferingChange"
        />
        <template v-if="enrolled">
          <button
            v-if="showCatalog"
            type="button"
            class="ws-btn"
            @click="$emit('catalog')"
          >
            课程目录
          </button>
          <button
            type="button"
            class="ws-btn ws-btn-primary hero-continue-btn"
            @click="$emit('continue')"
          >
            继续学习
            <AppIcon name="arrow-right" :size="15" aria-hidden="true" />
          </button>
        </template>
        <button
          v-else-if="canEnroll"
          type="button"
          class="ws-btn ws-btn-primary hero-enroll-btn"
          :disabled="enrolling"
          @click="$emit('enroll')"
        >
          {{ enrolling ? '选课中…' : '立即选课' }}
        </button>
        <span v-else class="ws-badge">待教师/管理员安排教学班</span>
      </div>
    </div>
  </section>
</template>

<style scoped>
.course-hero {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 0 0 6px;
  background: transparent;
  border: 0;
  border-radius: 0;
}

.hero-breadcrumb {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--ws-muted, #596862);
}

.breadcrumb-link {
  background: none;
  border: 0;
  padding: 0;
  color: var(--ws-muted, #596862);
  font-size: 13px;
  cursor: pointer;
}

.breadcrumb-link:hover {
  color: var(--ws-primary, #136548);
  text-decoration: underline;
}

.breadcrumb-current {
  color: var(--ws-muted, #596862);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.hero-body {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 20px;
  min-width: 0;
}

.hero-cover {
  flex-shrink: 0;
  width: 60px;
  aspect-ratio: 1 / 1;
  border-radius: var(--ws-radius, 4px);
  overflow: hidden;
  background: var(--ws-surface-subtle, #f6f6f2);
  border: 1px solid var(--ws-border, #e1e4df);
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--ws-faint, #687570);
}

.hero-cover__img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.hero-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.hero-identity {
  min-width: 0;
}

.hero-title {
  margin: 0;
  font-family: var(--ws-font-title, Georgia, serif);
  font-size: var(--ws-title-size, 32px);
  font-weight: 600;
  color: var(--ws-ink, #222a29);
  letter-spacing: -0.015em;
  line-height: 1.24;
  white-space: normal;
  overflow-wrap: anywhere;
}

.hero-desc {
  margin: 8px 0 0;
  font-size: var(--ws-body-size, 14px);
  color: var(--ws-muted, #596862);
  line-height: 1.65;
  overflow-wrap: break-word;
  min-width: 0;
}

.hero-desc :deep(> :first-child) {
  margin-top: 0;
}

.hero-desc :deep(> :last-child) {
  margin-bottom: 0;
}

.hero-desc :deep(h1),
.hero-desc :deep(h2),
.hero-desc :deep(h3),
.hero-desc :deep(h4) {
  margin: 12px 0 6px;
  font-weight: 600;
  line-height: 1.4;
  color: var(--ws-ink, #222a29);
}

.hero-desc :deep(h1),
.hero-desc :deep(h2) {
  font-size: 15px;
}

.hero-desc :deep(h3),
.hero-desc :deep(h4) {
  font-size: 14px;
}

.hero-desc :deep(p) {
  margin: 6px 0;
}

.hero-desc :deep(ul),
.hero-desc :deep(ol) {
  margin: 6px 0;
  padding-left: 20px;
}

.hero-desc :deep(li) {
  margin: 3px 0;
}

.hero-desc :deep(blockquote) {
  margin: 8px 0;
  padding: 6px 12px;
  border-left: 3px solid var(--ws-border-strong, #cfd5cf);
  background: var(--ws-surface-subtle, #f6f6f2);
  color: var(--ws-ink, #222a29);
}

.hero-desc :deep(code:not(pre code)) {
  padding: 1px 5px;
  border: 1px solid var(--ws-border, #e1e4df);
  border-radius: 3px;
  background: var(--ws-surface-subtle, #f6f6f2);
  color: var(--ws-ink, #222a29);
  font-family: var(--ws-font-mono, monospace);
  font-size: 0.9em;
}

.hero-desc :deep(pre) {
  margin: 8px 0;
  padding: 10px 12px;
  max-width: 100%;
  overflow-x: auto;
  border: 1px solid var(--ws-border, #e1e4df);
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-surface-subtle, #f6f6f2);
  color: var(--ws-ink, #222a29);
  font-family: var(--ws-font-mono, monospace);
  font-size: 12.5px;
  line-height: 1.6;
  white-space: pre;
  word-break: normal;
  overflow-wrap: normal;
}

.hero-desc :deep(pre code) {
  padding: 0;
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  white-space: pre;
  word-break: normal;
  overflow-wrap: normal;
}

.hero-desc :deep(a) {
  color: var(--ws-primary, #136548);
  text-decoration: underline;
  text-underline-offset: 2px;
}

.hero-desc :deep(table) {
  width: 100%;
  border-collapse: collapse;
  margin: 8px 0;
  font-size: 13px;
}

.hero-desc :deep(th),
.hero-desc :deep(td) {
  padding: 6px 10px;
  border: 1px solid var(--ws-border, #e1e4df);
  text-align: left;
}

.hero-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 10px;
  min-width: 0;
  color: var(--ws-muted, #596862);
  font-size: var(--ws-body-size, 14px);
}

.hero-chip {
  min-width: 0;
  max-width: 100%;
  padding: 2px 8px;
  border: 1px solid var(--ws-border, #e1e4df);
  border-radius: var(--ws-radius, 4px);
  background: transparent;
  color: var(--ws-muted, #596862);
  font-size: var(--ws-secondary-size, 13px);
  font-weight: 400;
  line-height: 1.45;
  white-space: normal;
  overflow-wrap: anywhere;
}

.hero-chip.is-plain {
  padding: 0;
  border-color: transparent;
}

.hero-sep {
  color: var(--ws-border-strong, #cfd5cf);
}

.hero-progress {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px 14px;
  margin-top: 2px;
}

.hero-progress-text {
  font-size: var(--ws-secondary-size, 13px);
  color: var(--ws-muted, #596862);
}

.hero-progress-text.is-unknown {
  color: var(--ws-faint, #687570);
}

.hero-progress-bar {
  width: 180px;
  max-width: 100%;
}

.hero-cta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
  flex-shrink: 0;
  padding-top: 2px;
}

.hero-offering-select {
  min-width: 180px;
  max-width: 280px;
}

@media (max-width: 900px) {
  .hero-body {
    flex-direction: column;
    align-items: stretch;
    gap: 14px;
  }
  .hero-title {
    font-size: 26px;
  }
  .hero-cta {
    justify-content: flex-start;
  }
  .hero-offering-select {
    width: 100%;
    max-width: none;
  }
}
</style>
