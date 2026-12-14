<script setup>
import { useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import { useNotificationCenter } from '../../composables/useNotificationCenter.js'

const router = useRouter()
const { items, unreadCount, loading, failed, marking, load, markRead, markAllRead } = useNotificationCenter()

const toneMap = {
  urgent: 'danger',
  important: 'warning',
  normal: 'info',
}

function tone(item) {
  if (item.type === 'work') return item.priority === 'urgent' ? 'danger' : item.priority === 'important' ? 'warning' : 'info'
  return toneMap[item.priority] || 'info'
}

</script>

<template>
  <AppLayout content-mode="list">
    <section class="notifications-page">
      <section class="page-head">
        <div class="ph-title">
          <p class="eyebrow">系统 / 通知</p>
          <h1>通知中心</h1>
          <p class="lead">待办任务与课程公告会持久化在这里，已读状态跨设备同步。</p>
        </div>
        <div class="ph-actions">
          <button type="button" class="btn btn-secondary" :disabled="loading || failed || marking || !unreadCount" @click="markAllRead">全部已读</button>
        </div>
      </section>
      <section class="panel">
        <div class="panel-body">
          <div v-if="loading" class="note">加载中…</div>
          <div v-else-if="failed" class="note" role="alert">
            加载通知失败 <button type="button" class="btn btn-ghost btn-sm" @click="load()">重试</button>
          </div>
          <div v-else-if="items.length === 0" class="empty">
            <div class="empty-mark"><AppIcon name="notification" :size="20" /></div>
            <h3>暂无通知</h3>
          </div>
          <div v-else class="note-list">
            <article v-for="item in items" :key="item.id" class="note-row">
              <span class="note-dot" :class="`dot-${tone(item)}`"></span>
              <component
                :is="item.route ? 'button' : 'div'"
                class="note-main"
                :type="item.route ? 'button' : undefined"
                @click="item.route && router.push(item.route)"
              >
                <strong>{{ item.title }}</strong>
                <small>{{ item.content }}</small>
              </component>
              <span v-if="item.is_read" class="badge badge-neutral">已读</span>
              <button v-else type="button" class="btn btn-ghost btn-sm" :disabled="marking" @click="markRead(item)">标记已读</button>
            </article>
          </div>
        </div>
      </section>
    </section>
  </AppLayout>
</template>

<style scoped>
.notifications-page { display: flex; flex-direction: column; gap: var(--space-5); }
.note { color: var(--muted); padding: 12px 0; }
.note-list { display: flex; flex-direction: column; }
.note-row { display: flex; align-items: center; gap: 10px; padding: 12px 10px; border: 0; border-bottom: 1px solid var(--border); background: transparent; text-align: left; }
.note-row:last-child { border-bottom: 0; }
.note-row:hover { background: var(--surface-sunken); }
.note-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--info); flex: none; }
.dot-danger { background: var(--danger); }
.dot-warning { background: var(--warning); }
.note-main { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
button.note-main { border: 0; background: transparent; padding: 0; text-align: left; cursor: pointer; }
.note-main strong { color: var(--fg); }
.note-main small { color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
</style>
