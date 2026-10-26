<script setup>
// 学生通知中心（批次 2 / G-14）：AI 评分完成、教师改分、成绩异议进度与结果。
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import DashboardAsyncState from '../../components/dashboard/DashboardAsyncState.vue'
import { notificationsAPI } from '../../api/notifications.js'
import { appealsAPI } from '../../api/appeals.js'
import { useAppStore } from '../../stores/app.js'
import { formatDateTime } from '../../utils/format.js'

const router = useRouter()
const app = useAppStore()
const items = ref([])
const unreadCount = ref(0)
const loading = ref(true)
const failed = ref(false)
const unreadOnly = ref(false)
const marking = ref(false)

// 「我的成绩异议」：查看进度、补充说明、撤回，以及发起新申请
const tab = ref('notifications')
const appeals = ref([])
const appealsLoading = ref(false)
const appealsFailed = ref(false)
const replyTarget = ref(null)
const replyText = ref('')
const applying = ref(false)
const applyForm = reactive({ target_kind: 'submission', target_id: null, reason: '' })
const appealStatusText = { pending: '待处理', regrading: '重评中', adjusted: '已改分', upheld: '维持原分', rejected: '未受理', withdrawn: '已撤回' }
const appealKindLabels = {
  submission: '作业提交',
  exam_answer: '考试编程题',
  lab_submission: '实验提交',
  practice_submission: '练习提交',
}
function appealKindLabel(kind) { return appealKindLabels[kind] || kind }

const typeMeta = {
  grading: { label: '评分', icon: 'brain' },
  appeal: { label: '成绩异议', icon: 'clipboard' },
  work: { label: '待办', icon: 'assignment' },
  announcement: { label: '公告', icon: 'notification' },
}

const visibleItems = computed(() => items.value)
const hasItems = computed(() => visibleItems.value.length > 0)

async function load() {
  loading.value = true
  failed.value = false
  try {
    const res = await notificationsAPI.list(unreadOnly.value ? { unread_only: true } : {})
    items.value = res.data.items || []
    unreadCount.value = res.data.unread_count || 0
  } catch {
    failed.value = true
  } finally {
    loading.value = false
  }
}

async function openItem(item) {
  if (!item.is_read) {
    try {
      await notificationsAPI.markRead(item.id)
      item.is_read = true
      unreadCount.value = Math.max(0, unreadCount.value - 1)
    } catch {
      app.showToast('标记已读失败，请稍后重试', 'error')
    }
  }
  if (item.route) router.push(item.route)
}

async function markAllRead() {
  if (marking.value || unreadCount.value === 0) return
  marking.value = true
  try {
    await notificationsAPI.markAllRead()
    app.showToast('已全部标记为已读', 'success')
    await load()
  } catch {
    app.showToast('操作失败，请稍后重试', 'error')
  } finally {
    marking.value = false
  }
}

function toggleUnreadOnly() {
  unreadOnly.value = !unreadOnly.value
  load()
}

async function loadAppeals() {
  appealsLoading.value = true
  appealsFailed.value = false
  try {
    const res = await appealsAPI.mine()
    appeals.value = res.data.items || []
  } catch {
    appealsFailed.value = true
  } finally {
    appealsLoading.value = false
  }
}

function switchTab(next) {
  if (tab.value === next) return
  tab.value = next
  if (next === 'appeals' && appeals.value.length === 0 && !appealsLoading.value) loadAppeals()
}

function startReply(appeal) {
  replyTarget.value = appeal
  replyText.value = appeal.student_reply || ''
}

async function submitReply() {
  if (!replyTarget.value || !replyText.value.trim()) return
  try {
    await appealsAPI.reply(replyTarget.value.id, replyText.value.trim())
    app.showToast('补充说明已提交', 'success')
    replyTarget.value = null
    await loadAppeals()
  } catch {
    app.showToast('补充说明提交失败，请稍后重试', 'error')
  }
}

async function withdrawAppeal(appeal) {
  try {
    await appealsAPI.withdraw(appeal.id)
    app.showToast('已撤回异议，可重新申请', 'success')
    await loadAppeals()
  } catch (e) {
    app.showToast(e.response?.data?.detail?.message || '撤回失败，请稍后重试', 'error')
  }
}

async function submitApply() {
  if (applying.value) return
  const reason = applyForm.reason.trim()
  if (!applyForm.target_id) { app.showToast('请填写成绩记录 ID', 'error'); return }
  if (reason.length < 20 || reason.length > 2000) { app.showToast('异议说明需 20-2000 字', 'error'); return }
  applying.value = true
  try {
    await appealsAPI.create({ target_kind: applyForm.target_kind, target_id: Number(applyForm.target_id), reason })
    app.showToast('异议已提交，处理结果会在这里更新', 'success')
    applyForm.target_id = null
    applyForm.reason = ''
    await loadAppeals()
  } catch (e) {
    const detail = e.response?.data?.detail
    app.showToast(detail?.message || '提交失败，请稍后重试', 'error')
  } finally {
    applying.value = false
  }
}

onMounted(() => { load(); loadAppeals() })
</script>

<template>
  <AppLayout content-mode="list">
    <section class="notification-center">
      <header class="page-head notice-hero">
        <div class="ph-title">
          <p class="eyebrow">NOTIFICATIONS</p>
          <h1>通知中心</h1>
          <p class="lead subtitle">评分结果、成绩异议进度与教师处理结果都会显示在这里</p>
        </div>
        <div class="hero-actions">
          <div class="unread-summary" aria-live="polite">
            <span class="hero-dot" aria-hidden="true"></span>
            <span><strong>{{ unreadCount }}</strong> 条未读</span>
          </div>
          <button type="button" class="btn btn-secondary btn-sm" :disabled="marking || unreadCount === 0" @click="markAllRead">
            <AppIcon name="check" :size="14" />全部已读
          </button>
        </div>
      </header>

      <div class="center-toolbar">
        <nav class="primary-tabs" role="tablist" aria-label="通知视图切换">
          <button type="button" class="tab" :class="{ active: tab === 'notifications' }" role="tab" :aria-selected="tab === 'notifications'" @click="switchTab('notifications')">
            <AppIcon name="notification" :size="15" />通知列表
            <span class="tab-count">{{ items.length }}</span>
          </button>
          <button type="button" class="tab" :class="{ active: tab === 'appeals' }" role="tab" :aria-selected="tab === 'appeals'" @click="switchTab('appeals')">
            <AppIcon name="clipboard" :size="15" />我的成绩异议
            <span class="tab-count">{{ appeals.length }}</span>
          </button>
        </nav>
        <div v-if="tab === 'notifications'" class="filter-segment" role="group" aria-label="通知筛选">
          <button type="button" class="seg-btn" :class="{ active: !unreadOnly }" :aria-pressed="!unreadOnly" @click="unreadOnly && toggleUnreadOnly()">全部通知</button>
          <button type="button" class="seg-btn" :class="{ active: unreadOnly }" :aria-pressed="unreadOnly" @click="!unreadOnly && toggleUnreadOnly()">
            仅未读
            <span v-if="unreadCount" class="seg-count">{{ unreadCount }}</span>
          </button>
        </div>
      </div>

      <template v-if="tab === 'notifications'">
        <section class="notice-list-panel" aria-label="通知列表">
          <header class="list-head">
            <div>
              <h2>最新通知</h2>
              <p>{{ unreadOnly ? '只显示尚未读取的通知' : '评分、异议与教师处理结果会实时汇总到这里' }}</p>
            </div>
            <span class="list-count">{{ visibleItems.length }} 条</span>
          </header>
          <DashboardAsyncState
            :loading="loading"
            :error="failed"
            :empty="!hasItems"
            :empty-title="unreadOnly ? '没有未读通知' : '暂无通知'"
            :empty-body="unreadOnly ? '切换「全部通知」可以查看历史消息' : '评分或异议处理产生结果后会显示在这里'"
            @retry="load"
          >
            <div class="notice-list">
              <article
                v-for="item in visibleItems"
                :key="item.id"
                class="notice-card"
                :class="{ unread: !item.is_read }"
                :data-type="item.type"
              >
                <span v-if="!item.is_read" class="unread-bar" aria-hidden="true"></span>
                <div class="notice-mark" aria-hidden="true"><AppIcon :name="(typeMeta[item.type] || {}).icon || 'notification'" :size="17" /></div>
                <div class="notice-body">
                  <header class="notice-head">
                    <div class="notice-title-wrap">
                      <h3 class="notice-title">{{ item.title }}</h3>
                      <span class="notice-tag" :data-type="item.type">{{ (typeMeta[item.type] || {}).label || item.type }}</span>
                    </div>
                    <span v-if="!item.is_read" class="unread-badge">未读</span>
                  </header>
                  <p v-if="item.content" class="notice-content">{{ item.content }}</p>
                  <footer class="notice-foot">
                    <span class="notice-time"><AppIcon name="clock" :size="13" />{{ formatDateTime(item.created_at) }}</span>
                    <button v-if="item.route" type="button" class="text-btn notice-link" @click="openItem(item)">
                      查看详情<AppIcon name="arrow-right" :size="13" />
                    </button>
                    <button v-else-if="!item.is_read" type="button" class="text-btn notice-link" @click="openItem(item)">标记已读</button>
                  </footer>
                </div>
              </article>
            </div>
          </DashboardAsyncState>
        </section>
      </template>

      <template v-else>
        <div class="appeals-layout">
          <section class="appeals-panel" aria-label="我的成绩异议">
            <header class="panel-head">
              <div>
                <h2>我的成绩异议</h2>
                <p>处理进度与教师反馈会在这里更新</p>
              </div>
              <span class="list-count">{{ appeals.length }} 条</span>
            </header>
            <DashboardAsyncState
              :loading="appealsLoading"
              :error="appealsFailed"
              :empty="appeals.length === 0"
              empty-title="还没有提交过成绩异议"
              empty-body="填写成绩记录信息即可申请复核，处理进度会在这里更新"
              @retry="loadAppeals"
            >
              <div class="appeal-list">
                <article v-for="appeal in appeals" :key="appeal.id" class="appeal-card" :data-status="appeal.status">
                  <header class="appeal-head">
                    <div class="appeal-title-wrap">
                      <h3 class="appeal-title">{{ appeal.title || '成绩记录' }} <span class="appeal-id">#{{ appeal.target_id }}</span></h3>
                      <span class="appeal-status" :data-status="appeal.status">{{ appealStatusText[appeal.status] || appeal.status }}</span>
                    </div>
                    <span class="appeal-kind">{{ appealKindLabel(appeal.target_kind) }}</span>
                  </header>
                  <p class="appeal-reason">{{ appeal.reason }}</p>
                  <div v-if="appeal.handler_comment" class="teacher-note">
                    <span class="note-label">教师处理</span>
                    <p>{{ appeal.handler_comment }}</p>
                  </div>
                  <div v-if="appeal.score_after != null" class="score-shift">
                    <span class="score-before">{{ appeal.score_before ?? '—' }}</span>
                    <AppIcon name="arrow-right" :size="14" />
                    <span class="score-after">{{ appeal.score_after }}</span>
                  </div>
                  <footer class="notice-foot">
                    <span class="notice-time"><AppIcon name="clock" :size="13" />{{ formatDateTime(appeal.created_at) }}</span>
                    <div class="appeal-actions">
                      <template v-if="appeal.status === 'pending' || appeal.status === 'regrading'">
                        <button type="button" class="text-btn" @click="startReply(appeal)">补充说明</button>
                        <button type="button" class="text-btn text-btn-danger" @click="withdrawAppeal(appeal)">撤回申请</button>
                      </template>
                      <span v-else class="resolved-text">已处理完成</span>
                    </div>
                  </footer>
                </article>
              </div>
            </DashboardAsyncState>
          </section>

          <aside class="appeal-apply" aria-label="申请成绩异议">
            <header class="panel-head">
              <div>
                <h2>申请成绩异议</h2>
                <p>仅覆盖实际参与计分的 AI 评分结果</p>
              </div>
              <span class="apply-badge">7 天内</span>
            </header>
            <div class="apply-grid">
              <label class="field">
                <span>成绩类型</span>
                <DsSelect v-model="applyForm.target_kind">
                  <option value="submission">作业提交</option>
                  <option value="exam_answer">考试编程题</option>
                  <option value="lab_submission">实验提交</option>
                  <option value="practice_submission">练习提交</option>
                </DsSelect>
              </label>
              <label class="field">
                <span>成绩记录 ID</span>
                <input v-model.number="applyForm.target_id" class="input" type="number" min="1" step="1" />
              </label>
            </div>
            <label class="field">
              <span>异议说明（20-2000 字）<span class="char-count">{{ applyForm.reason.length }} / 2000</span></span>
              <textarea v-model="applyForm.reason" class="input" rows="4" placeholder="说明你认为评分有误的具体理由，例如：某组测试的预期结果与实际运行结果不一致。"></textarea>
            </label>
            <button type="button" class="btn btn-primary apply-submit" :disabled="applying" @click="submitApply">
              <AppIcon name="clipboard" :size="15" />{{ applying ? '提交中…' : '提交异议' }}
            </button>
            <p class="apply-hint"><AppIcon name="clock" :size="13" />成绩公布后 7 天内可申请；总评成绩册不提供异议入口。</p>
          </aside>
        </div>
      </template>

      <div v-if="replyTarget" class="handle-mask" role="dialog" aria-modal="true" aria-label="补充异议说明">
        <div class="handle-card">
          <h2>补充说明（异议 #{{ replyTarget.id }}）</h2>
          <label class="field">
            <span>补充内容</span>
            <textarea v-model="replyText" class="input" rows="3"></textarea>
          </label>
          <footer class="handle-actions">
            <button type="button" class="btn btn-secondary btn-sm" @click="replyTarget = null">取消</button>
            <button type="button" class="btn btn-primary btn-sm" :disabled="!replyText.trim()" @click="submitReply">提交</button>
          </footer>
        </div>
      </div>
    </section>
  </AppLayout>
</template>

<style scoped>
.notification-center { display: flex; flex-direction: column; gap: var(--space-5); width: 100%; max-width: 960px; min-width: 0; margin-inline: auto; }
.notice-hero { align-items: flex-end; }
.notice-hero h1 { margin: 2px 0 0; }
.notice-hero .subtitle { max-width: 70ch; }
.hero-actions { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; }
.unread-summary { display: flex; align-items: center; gap: 8px; min-height: 34px; padding: 0 13px; border: 1px solid var(--border); border-radius: var(--radius-md); background: var(--surface); color: var(--muted); font-size: var(--text-sm); }
.unread-summary strong { color: var(--accent); font-family: var(--font-mono); font-size: var(--text-lg); line-height: 1; }
.hero-dot { width: 7px; height: 7px; border-radius: 50%; background: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }
.center-toolbar { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); flex-wrap: wrap; }
.primary-tabs { display: flex; gap: 6px; min-width: 0; }
.tab { display: inline-flex; align-items: center; gap: 7px; height: 36px; padding: 0 12px; border: 1px solid transparent; border-radius: var(--radius-md); background: transparent; color: var(--muted); font-size: var(--text-base); cursor: pointer; transition: background .12s ease, border-color .12s ease, color .12s ease; }
.tab:hover { color: var(--fg); background: var(--surface-sunken); }
.tab.active { color: var(--fg); background: var(--accent-soft); border-color: color-mix(in oklch, var(--accent) 16%, transparent); font-weight: 600; }
.tab.active :deep(svg) { color: var(--accent); }
.tab-count { min-width: 20px; height: 20px; padding: 0 6px; display: inline-grid; place-items: center; border-radius: var(--radius-full); background: var(--surface-sunken); color: var(--muted); font-family: var(--font-mono); font-size: 11px; font-weight: 600; }
.tab.active .tab-count { background: var(--surface); color: var(--accent); }
.filter-segment { display: inline-flex; gap: 2px; padding: 3px; border: 1px solid var(--border); border-radius: var(--radius-md); background: var(--surface-sunken); }
.seg-btn { display: inline-flex; align-items: center; gap: 6px; height: 28px; padding: 0 10px; border: 0; border-radius: calc(var(--radius-md) - 2px); background: transparent; color: var(--muted); font-size: var(--text-sm); cursor: pointer; }
.seg-btn:hover { color: var(--fg); }
.seg-btn.active { background: var(--surface); color: var(--fg); box-shadow: 0 1px 2px color-mix(in oklch, var(--fg) 8%, transparent); font-weight: 600; }
.seg-count { min-width: 18px; height: 18px; padding: 0 5px; display: inline-grid; place-items: center; border-radius: var(--radius-full); background: var(--accent-soft); color: var(--accent); font-family: var(--font-mono); font-size: 10px; }
.notice-list-panel { display: flex; flex-direction: column; gap: var(--space-3); min-width: 0; }
.list-head, .panel-head { display: flex; align-items: flex-end; justify-content: space-between; gap: var(--space-3); }
.list-head h2, .panel-head h2 { margin: 0; font-size: var(--text-lg); }
.list-head p, .panel-head p { margin: 3px 0 0; color: var(--muted); font-size: var(--text-sm); }
.list-count { flex: none; color: var(--faint); font-family: var(--font-mono); font-size: var(--text-sm); }
.notice-list, .appeal-list { display: flex; flex-direction: column; gap: 8px; }
.notice-card { position: relative; display: flex; gap: 10px; padding: 11px 13px; border: 1px solid var(--border); border-radius: var(--radius-md); background: var(--surface); transition: border-color .15s ease, background .15s ease, box-shadow .15s ease; overflow: hidden; }
.notice-card:hover { border-color: var(--border-strong); box-shadow: 0 2px 8px color-mix(in oklch, var(--fg) 6%, transparent); }
.notice-card.unread { border-color: color-mix(in oklch, var(--accent) 32%, var(--border)); background: color-mix(in oklch, var(--accent) 3%, var(--surface)); }
.unread-bar { position: absolute; left: 0; top: 10px; bottom: 10px; width: 3px; border-radius: 0 3px 3px 0; background: var(--accent); }
.notice-mark { display: grid; place-items: center; width: 34px; height: 34px; flex: none; border-radius: 10px; background: var(--type-bg, var(--surface-sunken)); color: var(--type-color, var(--muted)); }
.notice-card[data-type="grading"] { --type-color: var(--accent); --type-bg: var(--accent-soft); }
.notice-card[data-type="appeal"] { --type-color: var(--warning); --type-bg: var(--warning-bg); }
.notice-card[data-type="work"] { --type-color: var(--info); --type-bg: var(--info-bg); }
.notice-card[data-type="announcement"] { --type-color: var(--muted); --type-bg: var(--surface-sunken); }
.notice-body { min-width: 0; flex: 1; display: flex; flex-direction: column; gap: 3px; }
.notice-head { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--space-2); min-width: 0; }
.notice-title-wrap { display: flex; align-items: center; gap: var(--space-2); flex-wrap: wrap; min-width: 0; }
.notice-title { margin: 0; font-size: var(--text-md); font-weight: 600; overflow-wrap: anywhere; }
.notice-tag { padding: 2px 8px; border-radius: var(--radius-full); background: var(--type-bg, var(--surface-sunken)); color: var(--type-color, var(--faint)); font-size: var(--text-xs); font-weight: 600; white-space: nowrap; }
.unread-badge { display: inline-flex; align-items: center; gap: 5px; flex: none; color: var(--accent); font-size: var(--text-xs); font-weight: 600; }
.unread-badge::before { content: ''; width: 6px; height: 6px; border-radius: 50%; background: var(--accent); }
.notice-content { margin: 0; color: var(--muted); font-size: var(--text-base); line-height: var(--lh-body); overflow-wrap: anywhere; }
.notice-foot { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); margin-top: 0; color: var(--faint); font-size: var(--text-sm); }
.notice-time { display: inline-flex; align-items: center; gap: 5px; }
.notice-link { display: inline-flex; align-items: center; gap: 3px; padding: 0; color: var(--accent); font-size: var(--text-sm); font-weight: 500; }
.notice-link:hover { text-decoration: underline; }
.text-btn { border: none; background: none; color: var(--accent); font-size: var(--text-sm); cursor: pointer; }
.text-btn:hover { text-decoration: underline; }
.text-btn-danger { color: var(--danger); }
.appeals-layout { display: grid; grid-template-columns: minmax(0, 1.25fr) minmax(320px, .75fr); gap: var(--space-4); align-items: start; }
.appeals-panel, .appeal-apply { display: flex; flex-direction: column; gap: var(--space-3); min-width: 0; padding: var(--space-4); border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--surface); }
.appeal-apply { position: sticky; top: calc(var(--header-height) + var(--space-4)); }
.appeal-card { display: flex; flex-direction: column; gap: var(--space-2); padding: var(--space-3); border: 1px solid var(--border); border-radius: var(--radius-md); background: var(--surface); }
.appeal-card[data-status="pending"], .appeal-card[data-status="regrading"] { border-left: 3px solid var(--warning); }
.appeal-card[data-status="adjusted"] { border-left: 3px solid var(--success); }
.appeal-card[data-status="rejected"] { border-left: 3px solid var(--danger); }
.appeal-head { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--space-2); }
.appeal-title-wrap { display: flex; align-items: center; gap: var(--space-2); flex-wrap: wrap; min-width: 0; }
.appeal-title { margin: 0; font-size: var(--text-base); font-weight: 600; overflow-wrap: anywhere; }
.appeal-id { color: var(--faint); font-family: var(--font-mono); font-size: var(--text-xs); font-weight: 400; }
.appeal-status { padding: 2px 8px; border-radius: var(--radius-full); font-size: var(--text-xs); font-weight: 600; white-space: nowrap; }
.appeal-status[data-status="pending"], .appeal-status[data-status="regrading"] { color: var(--warning); background: var(--warning-bg); }
.appeal-status[data-status="adjusted"] { color: var(--success); background: var(--success-bg); }
.appeal-status[data-status="rejected"] { color: var(--danger); background: var(--danger-bg); }
.appeal-status[data-status="upheld"], .appeal-status[data-status="withdrawn"] { color: var(--muted); background: var(--surface-sunken); }
.appeal-kind { flex: none; color: var(--faint); font-size: var(--text-xs); }
.appeal-reason { margin: 0; color: var(--muted); font-size: var(--text-sm); line-height: var(--lh-body); overflow-wrap: anywhere; }
.teacher-note { padding: 8px 10px; border-radius: var(--radius-sm); background: var(--surface-sunken); }
.note-label { color: var(--faint); font-size: var(--text-xs); font-weight: 600; }
.teacher-note p { margin: 2px 0 0; color: var(--muted); font-size: var(--text-sm); }
.score-shift { display: inline-flex; align-items: center; gap: 7px; align-self: flex-start; padding: 4px 9px; border-radius: var(--radius-sm); background: var(--success-bg); color: var(--success); font-family: var(--font-mono); font-size: var(--text-sm); }
.score-before { color: var(--muted); text-decoration: line-through; }
.score-after { font-weight: 700; }
.appeal-actions { display: flex; align-items: center; gap: var(--space-3); }
.resolved-text { color: var(--faint); font-size: var(--text-sm); }
.apply-badge { flex: none; padding: 2px 8px; border-radius: var(--radius-full); background: var(--accent-soft); color: var(--accent); font-size: var(--text-xs); font-weight: 600; }
.apply-grid { display: grid; grid-template-columns: 1fr 1fr; gap: var(--space-3); }
.field { display: flex; flex-direction: column; gap: var(--space-1); font-size: var(--text-sm); color: var(--muted); }
.char-count { margin-left: 6px; color: var(--faint); font-family: var(--font-mono); font-size: var(--text-xs); }
.apply-submit { width: 100%; }
.apply-hint { display: flex; align-items: flex-start; gap: 5px; margin: 0; color: var(--faint); font-size: var(--text-xs); line-height: 1.5; }
.handle-mask { position: fixed; inset: 0; z-index: 40; display: grid; place-items: center; padding: var(--space-4); background: rgba(15, 23, 42, .45); }
.handle-card { width: min(520px, 100%); display: flex; flex-direction: column; gap: var(--space-3); padding: var(--space-5); border-radius: var(--radius-lg); background: var(--surface); }
.handle-card h2 { margin: 0; font-size: var(--text-lg); }
.handle-actions { display: flex; justify-content: flex-end; gap: var(--space-2); }
@media (min-width: 761px) {
  /* The global page-head turns into a column at 920px; the notification hero
     still has enough room for a title/actions row at tablet widths. */
  .notice-hero { flex-direction: row; align-items: flex-end; }
}
@media (max-width: 1100px) {
  .appeals-layout { grid-template-columns: minmax(0, 1fr); }
  .appeal-apply { position: static; }
}
@media (max-width: 760px) {
  .notice-hero { align-items: flex-start; }
  .hero-actions { width: 100%; justify-content: space-between; }
  .center-toolbar { align-items: flex-start; }
  .primary-tabs { width: 100%; overflow-x: auto; }
  .filter-segment { margin-bottom: 8px; }
  .notice-card { padding: var(--space-3); }
  .notice-mark { width: 34px; height: 34px; }
  .notice-foot { align-items: flex-start; flex-direction: column; gap: 6px; }
  .apply-grid { grid-template-columns: 1fr; }
}
@media (max-width: 560px) {
  .notice-card { gap: var(--space-2); }
  .notice-head { flex-wrap: wrap; }
  .list-head, .panel-head { align-items: flex-start; }
}
</style>
