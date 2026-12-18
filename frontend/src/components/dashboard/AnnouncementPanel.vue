<script setup>
// Shared announcement panel: real source/audience/unread state, defensive
// effective-time filtering, and plain-text notice bodies.
import { computed } from 'vue'
import { parseApiDateTime } from '../../utils/format.js'
import { isEffectiveNotice } from './dashboardUi.js'

const props = defineProps({
  announcements: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  error: { type: [Boolean, String], default: false },
  canPublish: { type: Boolean, default: false },
  showHeader: { type: Boolean, default: true },
  title: { type: String, default: '通知公告' },
  now: { type: [Number, Date, String], default: null },
})

defineEmits(['retry', 'mark-read', 'publish'])

const dateFmt = new Intl.DateTimeFormat('zh-CN', {
  month: 'numeric',
  day: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
})

// Even if a backend still returns future or expired notices, never present
// them as published/effective on the teacher workbench.
const visibleNotices = computed(() => {
  const fixedNow = props.now == null ? NaN : new Date(props.now).getTime()
  const referenceNow = Number.isFinite(fixedNow) ? fixedNow : Date.now()
  return props.announcements.filter((notice) => isEffectiveNotice(notice, referenceNow))
})
const hiddenCount = computed(() => Math.max(0, props.announcements.length - visibleNotices.value.length))
const unreadCount = computed(() => visibleNotices.value.filter((notice) => !notice.is_read).length)
const hasItems = computed(() => visibleNotices.value.length > 0)
const errorText = computed(() => (
  typeof props.error === 'string' && props.error ? props.error : '公告加载失败'
))

function sourceText(notice) {
  if (notice.scope === 'offering') return notice.course_title ? `${notice.course_title} · 班级公告` : '班级公告'
  if (notice.scope === 'course') return notice.course_title ? `${notice.course_title} · 课程公告` : '课程公告'
  if (notice.scope === 'global') return '全局公告'
  return '公告'
}

function audienceText(notice) {
  if (notice.audience_text) return `受众：${notice.audience_text}`
  if (notice.scope === 'offering') {
    const offering = notice.offering_name || notice.class_name || notice.offering_title
    return offering ? `受众：教学班（${offering}）学生` : '受众：教学班学生'
  }
  if (notice.scope === 'course') return '受众：课程范围学生'
  if (notice.scope === 'global') return '受众：全体学生'
  return ''
}

function formatDate(value) {
  if (!value) return ''
  const date = parseApiDateTime(value)
  return Number.isNaN(date.getTime()) ? '' : dateFmt.format(date)
}

function priorityLabel(priority) {
  return { normal: '普通', important: '重要', urgent: '紧急' }[priority] || '普通'
}
</script>

<template>
  <section class="announcement-panel" :aria-busy="loading ? 'true' : undefined">
    <div v-if="showHeader" class="panel-head">
      <h2 class="panel-title">{{ title }}</h2>
      <button v-if="canPublish" type="button" class="publish-btn" @click="$emit('publish')">发布公告</button>
    </div>

    <div v-if="loading" class="panel-state" role="status">加载中…</div>
    <div v-else-if="error" class="panel-state is-error" role="alert">
      <p class="state-text">{{ errorText }}</p>
      <button type="button" class="retry-btn" @click="$emit('retry')">重试</button>
    </div>
    <div v-else-if="!hasItems" class="panel-state">
      <p class="state-text">{{ announcements.length ? '暂无已生效公告' : '暂无公告' }}</p>
      <p v-if="hiddenCount" class="suppressed-note">另有 {{ hiddenCount }} 条公告尚未生效或已过期，未展示。</p>
    </div>

    <template v-else>
      <div class="panel-summary" role="status">共 {{ visibleNotices.length }} 条 · 未读 {{ unreadCount }} 条</div>
      <ul class="notice-list">
        <li
          v-for="notice in visibleNotices"
          :key="notice.id"
          class="notice-item"
          :class="{ unread: !notice.is_read }"
        >
          <span v-if="!notice.is_read" class="unread-dot" aria-label="未读"></span>
          <div class="notice-main">
            <div class="notice-title">
              <span class="notice-heading">{{ notice.title }}</span>
              <span class="priority-tag" :class="`priority-${notice.priority}`">{{ priorityLabel(notice.priority) }}</span>
              <span class="read-state" :class="{ 'is-unread': !notice.is_read }">{{ notice.is_read ? '已读' : '未读' }}</span>
            </div>
            <p class="notice-content">{{ notice.content }}</p>
            <div class="notice-meta">
              <span class="meta-source">{{ sourceText(notice) }}</span>
              <span v-if="audienceText(notice)" class="meta-audience">{{ audienceText(notice) }}</span>
              <span v-if="notice.author_name">{{ notice.author_name }}</span>
              <span v-if="formatDate(notice.published_at)">{{ formatDate(notice.published_at) }}</span>
              <span v-if="notice.expires_at">有效至 {{ formatDate(notice.expires_at) }}</span>
            </div>
          </div>
          <button
            v-if="!notice.is_read"
            type="button"
            class="mark-read-btn"
            @click="$emit('mark-read', notice)"
          >
            标记已读
          </button>
        </li>
      </ul>
      <p v-if="hiddenCount" class="suppressed-note">另有 {{ hiddenCount }} 条公告尚未生效或已过期，未展示。</p>
    </template>
  </section>
</template>

<style scoped>
.announcement-panel { display: flex; flex-direction: column; gap: 10px; color: var(--ta-ink, #222a29); }
.panel-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.panel-title { margin: 0; font-size: 16px; font-weight: 600; }
.publish-btn { min-height: 32px; padding: 0 12px; border: 1px solid var(--ta-line-strong, #cfd5cf); border-radius: 4px; background: #fff; color: var(--ta-ink, #222a29); font: inherit; font-size: 13px; font-weight: 500; cursor: pointer; }
.publish-btn:hover { border-color: var(--ta-green, #136548); color: var(--ta-green, #136548); }
.panel-summary { color: var(--ta-muted, #66706c); font-size: 13px; }
.panel-state { padding: 18px 4px; color: var(--ta-muted, #66706c); font-size: 14px; }
.panel-state.is-error { color: var(--ta-danger, #a23e33); }
.state-text { margin: 0 0 8px; }
.suppressed-note { margin: 4px 0 0; color: var(--ta-faint, #8a938f); font-size: 12px; line-height: 1.6; }
.retry-btn { min-height: 32px; padding: 0 12px; border: 1px solid var(--ta-line-strong, #cfd5cf); border-radius: 4px; background: #fff; color: var(--ta-ink, #222a29); font: inherit; font-size: 13px; cursor: pointer; }
.retry-btn:hover { border-color: var(--ta-green, #136548); color: var(--ta-green, #136548); }
.notice-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; }
.notice-item { display: flex; gap: 10px; align-items: flex-start; padding: 15px 0; border-top: 1px solid var(--ta-line, #e1e4df); }
.unread-dot { flex: none; width: 6px; height: 6px; margin-top: 8px; border-radius: 50%; background: var(--ta-green, #136548); }
.notice-main { flex: 1; min-width: 0; }
.notice-title { display: flex; align-items: center; flex-wrap: wrap; gap: 5px 8px; color: var(--ta-ink, #222a29); font-size: 15px; font-weight: 500; }
.notice-heading { overflow-wrap: anywhere; }
.priority-tag { display: inline-flex; min-height: 20px; align-items: center; padding: 0 7px; border-radius: 4px; background: #eef0ec; color: #46534f; font-size: 11px; font-weight: 500; }
.priority-important { background: #fcf1df; color: #8a5417; }
.priority-urgent { background: var(--ta-danger-bg, #faeae6); color: var(--ta-danger, #a23e33); }
.read-state { color: var(--ta-faint, #8a938f); font-size: 12px; font-weight: 400; }
.read-state.is-unread { color: var(--ta-green, #136548); font-weight: 600; }
.notice-content { margin: 6px 0 7px; color: #3d4a46; font-size: 14px; line-height: 1.65; white-space: pre-wrap; overflow-wrap: anywhere; }
.notice-meta { display: flex; flex-wrap: wrap; gap: 3px 10px; color: var(--ta-muted, #66706c); font-size: 12px; line-height: 1.6; }
.notice-meta > span + span::before { content: "·"; margin-right: 10px; color: #a2aaa6; }
.mark-read-btn { flex: none; min-height: 32px; padding: 0 10px; border: 1px solid var(--ta-line-strong, #cfd5cf); border-radius: 4px; background: #fff; color: var(--ta-green, #136548); font: inherit; font-size: 12px; cursor: pointer; }
.mark-read-btn:hover { border-color: var(--ta-green, #136548); background: #f4f8f4; }

@media (max-width: 720px) {
  .notice-item { flex-wrap: wrap; }
  .mark-read-btn { margin-left: 16px; min-height: 40px; }
  .panel-state { padding-block: 14px; }
}
</style>
