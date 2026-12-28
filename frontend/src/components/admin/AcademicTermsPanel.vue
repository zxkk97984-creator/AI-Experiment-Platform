<script setup>
import { computed, onBeforeUnmount, onMounted, ref, useId } from 'vue'
import { academicsAPI } from '../../api/academics.js'
import { examsAPI } from '../../api/exams.js'
import { offeringsAPI } from '../../api/offerings.js'
import { errorMessage } from '../../api/accountManagement.js'
import { useAdminContext } from '../../stores/adminContext.js'
import { formatDateTime } from '../../utils/format.js'
import AppIcon from '../ui/AppIcon.vue'
import WsDialog from '../workspace/WsDialog.vue'
import WsPagination from '../workspace/WsPagination.vue'

defineProps({
  embedded: { type: Boolean, default: false },
})

const dialogId = useId()
const adminContext = useAdminContext()
const rows = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = 20
const loadError = ref('')
const dialogError = ref('')
const notice = ref('')
const action = ref(null)
const busy = ref(false)
const loading = ref(false)

const blockedByExams = ref(false)
const blockedMessage = ref('')
const blockedExamsLoading = ref(false)
const blockedExams = ref([])
const blockedExamsLookupFailed = ref(false)

let generation = 0
let blockedCheckGeneration = 0

const statusLabels = {
  planned: '计划中',
  active: '进行中',
  closed: '已关闭',
}

const dateError = computed(() => {
  const a = action.value
  if (!a || (a.kind !== 'create' && a.kind !== 'edit')) return ''
  if (a.start_date && a.end_date && a.end_date < a.start_date) {
    return '结束日期不能早于开始日期。'
  }
  return ''
})

const dialogTitle = computed(() => {
  const a = action.value
  if (!a) return ''
  if (a.kind === 'close' && blockedByExams.value) return '当前学期还不能关闭'
  return {
    create: '新建学期',
    edit: '编辑学期',
    close: '关闭学期',
    reopen: '重新开启学期',
  }[a.kind] || '学期操作'
})

const canSubmit = computed(() => {
  const a = action.value
  if (!a || busy.value) return false
  if (a.kind === 'close') return !blockedByExams.value
  if (a.kind === 'reopen') return Boolean(String(a.reason || '').trim())
  return Boolean(
    String(a.code || '').trim()
    && String(a.name || '').trim()
    && a.start_date
    && a.end_date
    && !dateError.value,
  )
})

async function load() {
  const request = ++generation
  loading.value = true
  loadError.value = ''
  try {
    const { data } = await academicsAPI.listTerms({ page: page.value, page_size: pageSize })
    if (request === generation) {
      rows.value = data.items || []
      total.value = Number(data.total || 0)
    }
  } catch (e) {
    if (request === generation) loadError.value = errorMessage(e)
  } finally {
    if (request === generation) loading.value = false
  }
}

function resetBlockedState() {
  blockedCheckGeneration++
  blockedByExams.value = false
  blockedMessage.value = ''
  blockedExamsLoading.value = false
  blockedExams.value = []
  blockedExamsLookupFailed.value = false
}

function begin(kind, row = null) {
  resetBlockedState()
  dialogError.value = ''
  notice.value = ''
  action.value = {
    kind,
    row,
    code: row?.code || '',
    name: row?.name || '',
    start_date: row?.start_date || '',
    end_date: row?.end_date || '',
    status: row?.status === 'active' ? 'active' : 'planned',
    reason: '',
  }
}

function closeAction() {
  if (busy.value) return
  resetBlockedState()
  action.value = null
  dialogError.value = ''
}

async function loadBlockingExams(termId) {
  const ticket = ++blockedCheckGeneration
  blockedExamsLoading.value = true
  blockedExamsLookupFailed.value = false
  blockedExams.value = []
  try {
    const [examsRes, offeringsRes] = await Promise.all([
      examsAPI.list({ phase: 'active', page: 1, page_size: 50 }),
      offeringsAPI.options(),
    ])
    if (ticket !== blockedCheckGeneration) return
    const termOfferings = new Map()
    for (const offering of offeringsRes?.data?.items || []) {
      if (Number(offering.academic_term_id) === Number(termId)) {
        termOfferings.set(Number(offering.id), offering)
      }
    }
    const items = (examsRes?.data?.items || []).filter(
      exam => exam.offering_id != null && termOfferings.has(Number(exam.offering_id)),
    ).map(exam => ({
      ...exam,
      offering_label: termOfferings.get(Number(exam.offering_id))?.class_name || '',
    }))
    blockedExams.value = items
  } catch {
    if (ticket === blockedCheckGeneration) blockedExamsLookupFailed.value = true
  } finally {
    if (ticket === blockedCheckGeneration) blockedExamsLoading.value = false
  }
}

async function apply() {
  if (!canSubmit.value) return
  busy.value = true
  dialogError.value = ''
  try {
    const a = action.value
    if (a.kind === 'close') {
      await academicsAPI.closeTerm(a.row.id)
      notice.value = `已关闭学期「${a.row.name}」，教学数据已转为只读，行政班保持不变。`
    } else if (a.kind === 'reopen') {
      await academicsAPI.reopenTerm(a.row.id, { reason: a.reason.trim() })
      notice.value = `已重新开启学期「${a.row.name}」。`
    } else {
      const payload = {
        code: a.code.trim(),
        name: a.name.trim(),
        start_date: a.start_date,
        end_date: a.end_date,
        status: a.status,
      }
      if (a.row) await academicsAPI.updateTerm(a.row.id, payload)
      else await academicsAPI.createTerm(payload)
      notice.value = a.row ? `已更新学期「${payload.name}」。` : `已新建学期「${payload.name}」。`
    }
    resetBlockedState()
    action.value = null
    await Promise.all([load(), adminContext.load({ force: true })])
  } catch (e) {
    const detail = e.response?.data?.detail
    const code = typeof detail === 'object' ? detail?.code : ''
    const msg = errorMessage(e)
    if (action.value?.kind === 'close' && (code === 'EXAMS_IN_PROGRESS' || /考试未收卷/.test(msg))) {
      blockedByExams.value = true
      blockedMessage.value = msg || '仍有考试未完成收卷。请先核对考试状态，再重新检查。'
      loadBlockingExams(action.value.row.id)
    } else {
      dialogError.value = msg
    }
  } finally {
    busy.value = false
  }
}

function statusClass(status) {
  if (status === 'active') return 'acad-status-active'
  return 'acad-status-muted'
}

defineExpose({
  openCreate: () => begin('create'),
})

onMounted(load)
onBeforeUnmount(() => {
  generation++
  blockedCheckGeneration++
})
</script>

<template>
  <section class="admin-panel" aria-label="学期管理">
    <header v-if="!embedded" class="admin-section-head">
      <div>
        <h2>学期管理</h2>
        <p class="admin-muted">设置教学起止日期与学期状态；关闭学期不会归档行政班。</p>
      </div>
      <button class="ws-btn ws-btn-primary" type="button" @click="begin('create')">
        <AppIcon name="plus" :size="15" aria-hidden="true" />
        新建学期
      </button>
    </header>

    <div v-if="loadError" role="alert" class="ws-alert is-danger acad-inline-banner">
      <span>{{ loadError }}</span>
      <button type="button" class="ws-link" @click="load">重试</button>
    </div>

    <div v-if="notice" role="status" class="ws-alert">{{ notice }}</div>

    <div v-if="loading" class="acad-loading" role="status" aria-label="正在加载学期">
      <span v-for="i in 3" :key="i"></span>
    </div>

    <div v-else-if="!rows.length && !loadError" class="ws-empty">
      <strong>暂无学期</strong>
      <p>请先新建学期并设置起止日期，以便在授课安排中开设教学班。</p>
      <button type="button" class="ws-btn ws-btn-primary ws-btn-sm" @click="begin('create')">新建学期</button>
    </div>

    <div v-else-if="rows.length" class="ws-table-wrap">
      <table class="ws-table is-stackable">
        <thead>
          <tr>
            <th scope="col">学期 / 编码</th>
            <th scope="col">开始日期</th>
            <th scope="col">结束日期</th>
            <th scope="col">状态</th>
            <th scope="col" class="is-actions">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="term in rows" :key="term.id">
            <td data-label="学期 / 编码">
              <div class="acad-cell-primary">
                <strong>{{ term.name }}</strong>
                <small>{{ term.code }}</small>
              </div>
            </td>
            <td data-label="开始日期" class="is-numeric">{{ term.start_date }}</td>
            <td data-label="结束日期" class="is-numeric">{{ term.end_date }}</td>
            <td data-label="状态">
              <span :class="statusClass(term.status)">{{ statusLabels[term.status] || term.status }}</span>
            </td>
            <td data-label="操作" class="is-actions">
              <div class="acad-row-actions">
                <template v-if="term.status !== 'closed'">
                  <button type="button" class="ws-link" @click="begin('edit', term)">编辑</button>
                  <button type="button" class="ws-link" @click="begin('close', term)">关闭学期</button>
                </template>
                <button v-else type="button" class="ws-link" @click="begin('reopen', term)">重新开启</button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <WsPagination
      v-if="!loading && !loadError && total > pageSize"
      :page="page"
      :page-size="pageSize"
      :total="total"
      :show-page-size="false"
      aria-label="学期分页"
      @change="page = $event; load()"
    />

    <section class="acad-note-block">
      <h3>关闭前检查</h3>
      <p class="admin-muted">仍有考试未收卷，或教学班还有未发布的成绩草稿时不能关闭。关闭后该学期教学数据只读，已有成绩保留；行政班跨学期延续，不会被归档。</p>
    </section>

    <WsDialog
      :model-value="!!action"
      :title="dialogTitle"
      :size="action?.kind === 'close' || action?.kind === 'reopen' ? 'confirm' : 'form'"
      :danger="action?.kind === 'close'"
      :busy="busy"
      :close-on-backdrop="!busy"
      @update:model-value="val => { if (!val) closeAction() }"
    >
      <form v-if="action" :id="`${dialogId}-form`" class="acad-form" @submit.prevent="apply">
        <fieldset class="acad-fieldset" :disabled="busy">
          <div v-if="dialogError" role="alert" class="ws-alert is-danger">{{ dialogError }}</div>

          <template v-if="action.kind === 'create' || action.kind === 'edit'">
            <div class="ws-field">
              <label :for="`${dialogId}-code`">学期编码<span class="acad-required" aria-hidden="true">*</span></label>
              <input
                :id="`${dialogId}-code`"
                v-model="action.code"
                class="ws-input"
                placeholder="例如：2026-FALL"
                required
                maxlength="50"
              />
            </div>
            <div class="ws-field">
              <label :for="`${dialogId}-name`">学期名称<span class="acad-required" aria-hidden="true">*</span></label>
              <input
                :id="`${dialogId}-name`"
                v-model="action.name"
                class="ws-input"
                placeholder="例如：2026 年秋季学期"
                required
                maxlength="120"
              />
            </div>
            <div class="acad-form-row">
              <div class="ws-field">
                <label :for="`${dialogId}-start`">开始日期<span class="acad-required" aria-hidden="true">*</span></label>
                <input
                  :id="`${dialogId}-start`"
                  v-model="action.start_date"
                  class="ws-input"
                  type="date"
                  :aria-invalid="Boolean(dateError)"
                  required
                />
              </div>
              <div class="ws-field">
                <label :for="`${dialogId}-end`">结束日期<span class="acad-required" aria-hidden="true">*</span></label>
                <input
                  :id="`${dialogId}-end`"
                  v-model="action.end_date"
                  class="ws-input"
                  type="date"
                  :min="action.start_date || undefined"
                  :aria-invalid="Boolean(dateError)"
                  required
                />
              </div>
            </div>
            <p v-if="dateError" class="ws-error" role="alert">{{ dateError }}</p>
            <div class="ws-field">
              <label :for="`${dialogId}-status`">状态</label>
              <select :id="`${dialogId}-status`" v-model="action.status" class="acad-native-select">
                <option value="planned">计划中</option>
                <option value="active">进行中</option>
              </select>
            </div>
          </template>

          <template v-else-if="action.kind === 'close'">
            <p class="term-context">{{ action.row.name }}<span v-if="action.row.code" class="ws-mono"> · {{ action.row.code }}</span></p>

            <template v-if="blockedByExams">
              <div class="ws-alert is-danger" role="alert">
                {{ blockedMessage }}
              </div>
              <p v-if="blockedExamsLoading" class="admin-muted" role="status">正在检索本学期进行中的考试…</p>
              <template v-else>
                <ul v-if="blockedExams.length" class="acad-blocked-list" aria-label="未完成收卷的考试">
                  <li v-for="exam in blockedExams" :key="exam.id">
                    <div class="acad-blocked-copy">
                      <strong>{{ exam.title }}</strong>
                      <span>
                        <template v-if="exam.offering_label">{{ exam.offering_label }}</template>
                        <template v-if="exam.offering_label && exam.end_at"> / </template>
                        <template v-if="exam.end_at">{{ formatDateTime(exam.end_at) }} 统一收卷</template>
                      </span>
                    </div>
                    <RouterLink :to="`/admin/exams/${exam.id}/grades`" class="ws-link" @click="closeAction">
                      查看考试
                    </RouterLink>
                  </li>
                </ul>
                <p v-else class="admin-muted">
                  {{ blockedExamsLookupFailed ? '暂未能列出具体考试场次，请前往考试管理核对仍有未交答卷的考试。' : '未在当前进行中窗口检索到匹配场次（可能存在已过截止时间但仍有未交答卷的考试）。请前往考试管理核对。' }}
                </p>
                <div class="term-exams-entry">
                  <RouterLink :to="{ path: '/admin/exams', query: { tab: 'active' } }" class="ws-link" @click="closeAction">
                    前往考试管理核对
                    <AppIcon name="chevron-right" :size="15" aria-hidden="true" />
                  </RouterLink>
                </div>
              </template>
            </template>

            <template v-else>
              <div class="ws-alert is-warning">
                关闭 <strong>{{ action.row.name }}</strong> 后，该学期教学数据将进入只读状态，已有成绩保留。若仍有考试未完成收卷或未发布成绩草稿，系统将阻止关闭；行政班不会被归档。
              </div>
            </template>
          </template>

          <template v-else>
            <p class="term-context">{{ action.row.name }}<span v-if="action.row.code" class="ws-mono"> · {{ action.row.code }}</span></p>
            <div class="ws-field">
              <label :for="`${dialogId}-reason`">重新开启原因<span class="acad-required" aria-hidden="true">*</span></label>
              <input
                :id="`${dialogId}-reason`"
                v-model="action.reason"
                class="ws-input"
                placeholder="请说明重新开启该学期的原因"
                required
                maxlength="500"
              />
              <p class="ws-help">重新开启操作将记录至审计日志。</p>
            </div>
          </template>
        </fieldset>
      </form>
      <template #footer>
        <button type="button" class="ws-btn" data-cancel :disabled="busy" @click="closeAction">
          {{ action?.kind === 'close' && blockedByExams ? '返回学期列表' : '取消' }}
        </button>
        <button
          type="submit"
          :form="`${dialogId}-form`"
          class="ws-btn"
          :class="action?.kind === 'close' ? 'ws-btn-danger' : 'ws-btn-primary'"
          :disabled="!canSubmit"
        >
          {{
            busy
              ? '处理中…'
              : action?.kind === 'close'
                ? '关闭学期'
                : action?.kind === 'reopen'
                  ? '确认重新开启'
                  : action?.row
                    ? '保存修改'
                    : '确认创建'
          }}
        </button>
      </template>
    </WsDialog>
  </section>
</template>

<style scoped>
.term-context {
  margin: 0;
  color: var(--ws-muted, #596862);
  font-size: 14px;
}
.term-exams-entry {
  margin-top: 8px;
}
</style>
