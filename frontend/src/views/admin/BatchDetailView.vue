<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import TeacherPagination from '../../components/teacher/TeacherPagination.vue'
import TeacherDialog from '../../components/teacher/ui/TeacherDialog.vue'
import WsDialog from '../../components/workspace/WsDialog.vue'
import WsPagination from '../../components/workspace/WsPagination.vue'
import CredentialExportPanel from '../../components/admin/CredentialExportPanel.vue'
import { accountAPI, batchKinds, batchStatuses, downloadBlob, errorMessage } from '../../api/accountManagement.js'
import { areaPathForRole } from '../../router/roleHome.js'
import { useAuthStore } from '../../stores/auth.js'
import { formatDateTime, parseApiDateTime } from '../../utils/format.js'
const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const role = computed(() => auth.role || auth.user?.role || '')
const isTeacher = computed(() => role.value === 'teacher')
const area = (suffix) => areaPathForRole(role.value, suffix)
const batch = ref(null)
const isClassArchiveBatch = computed(() => ['administrative_classes', 'administrative_class_import'].includes(batch.value?.kind))
const page = ref(1)
const error = ref('')
const busy = ref(false)
const acknowledged = ref(false)
const password = ref('')
const reason = ref('')
const reviewOpen = ref(false)
const confirmOpen = ref(false)
const rowFilter = ref('all')
const reuploadInput = ref(null)
const adminReuploadInput = ref(null)
const staleReason = ref('')
const highlightedRow = ref(null)
let autoOpenedFor = null
let timer
let disposed = false
let generation = 0
const batchErrors = {
  PREVIEW_CHANGED: '名单或班级发生变化，请重新上传预检',
  PREVIEW_EXPIRED: '预检摘要已过期，系统没有执行本次操作，请重新预检',
  POLICY_CHANGED: '临时凭据策略已变化，请重新预检后再确认',
  ACTOR_UNAVAILABLE: '操作人的权限已变化，任务已停止',
  DATABASE_CONFLICT: '数据发生并发冲突，请核对结果后重新预检',
  RETRY_EXHAUSTED: '后台任务多次重试未成功，请联系管理员检查服务',
  ACCOUNT_SECRET_INVALID: '账号加密配置不可用，请联系系统维护人员',
}
const names = { new_accounts: '新账号', new_classes: '新建行政班', reused_accounts: '复用账号', memberships: '班级关系', filled_departments: '补全院系', enrolled: '已入班', already_enrolled: '已在班', unchanged: '无变化', errors: '错误行', selected: '已选择', eligible: '可重置', skipped: '跳过', succeeded: '成功', create_class: '新教学班' }
const fieldLabels = { student_no: '学号', real_name: '姓名', department: '院系', class_code: '行政班编码', class_name: '行政班名称', major_code: '专业编码', entry_year: '入学年份' }
const summary = computed(() => {
  const values = { ...batch.value?.summary }
  if (batch.value?.progress) {
    delete values.eligible
    values.succeeded = batch.value.progress.succeeded ?? 0
    values.skipped = batch.value.progress.skipped ?? 0
  }
  return Object.entries(values).filter(([k]) => names[k])
})
// §7 复核矩阵：密码重置、绑定教学班的导入与教师导入都必须复核操作人密码并填写原因；
// 管理员无 offering 的旧导入保持仅勾选确认。
const needsReview = computed(() => batch.value?.kind === 'password_reset'
  || Boolean(batch.value?.scope?.offering_id)
  || batch.value?.scope?.class_policy === 'required'
  || role.value === 'teacher')
const passwordLabel = computed(() => role.value === 'teacher' ? '当前密码' : '管理员当前密码')
const reasonLabel = computed(() => batch.value?.kind === 'password_reset' ? '重置原因' : '操作原因')
const reviewReady = computed(() => !needsReview.value || (Boolean(password.value.trim()) && Boolean(reason.value.trim())))
// 批量建班/建号前二次确认：数量来自预检汇总，避免误点直接执行。
const newClassCount = computed(() => Number(batch.value?.summary?.new_classes || 0))
const newAccountCount = computed(() => Number(batch.value?.summary?.new_accounts || 0))
const reusedAccountCount = computed(() => Number(batch.value?.summary?.reused_accounts || 0))
const needsSecondConfirm = computed(() => newClassCount.value > 0 || newAccountCount.value > 0)

function fieldLabel(field) { return fieldLabels[field] || field || '' }
function detailText(detail, rowNumber) {
  const row = detail.row ?? rowNumber ?? '?'
  const conflict = detail.conflict_with_row
  if (detail.code === 'STUDENT_IDENTITY_CONFLICT' && conflict != null) {
    return `第 ${row} 行与第 ${conflict} 行学号相同，${detail.field === 'department' ? '院系' : '姓名'}不同。`
  }
  if (detail.code === 'CLASS_DEFINITION_CONFLICT' && conflict != null) return `第 ${row} 行与第 ${conflict} 行行政班编码相同，档案不同。`
  if (detail.code === 'STUDENT_MULTIPLE_CLASSES' && conflict != null) return `第 ${row} 行与第 ${conflict} 行学号相同，行政班不同。`
  if (conflict != null) return `第 ${row} 行与第 ${conflict} 行冲突${fieldLabel(detail.field) ? `（${fieldLabel(detail.field)}）` : ''}：${detail.message || '资料不一致'}。`
  const label = fieldLabel(detail.field)
  return `第 ${row} 行${label ? ` · ${label}` : ''}：${detail.message || '内容有误'}。`
}
function rowErrorDetails(row) {
  const result = row.result || {}
  const details = Array.isArray(result.error_details) ? result.error_details : Array.isArray(row.error_details) ? row.error_details : []
  if (details.length) return details.map(item => ({ ...item, row: item.row ?? row.row_number }))
  const strings = Array.isArray(result.errors) ? result.errors : Array.isArray(row.errors) ? row.errors : []
  return strings.map(message => ({ row: row.row_number, field: result.error_field || row.error_field || null, message, conflict_with_row: result.conflict_with_row ?? row.conflict_with_row ?? null }))
}
function rowErrorTexts(row) {
  return rowErrorDetails(row).map(detail => detailText(detail, row.row_number))
}
const topErrors = computed(() => {
  if (!batch.value) return []
  const items = Array.isArray(batch.value.items) ? batch.value.items : []
  const fromItems = items.flatMap(row => rowErrorDetails(row).map(detail => detailText(detail, row.row_number)))
  const raw = batch.value.error_details || batch.value.errors || batch.value.error_summary?.items || batch.value.error_summary?.first_errors || []
  const extra = Array.isArray(raw) ? raw.map(item => typeof item === 'string' ? item : detailText(item, item.row ?? item.row_number ?? '?')) : []
  return [...new Set([...fromItems, ...extra])]
})
const errorCount = computed(() => Math.max(
  Number(batch.value?.summary?.errors || 0),
  Number(batch.value?.error_count ?? batch.value?.errors_count ?? 0),
  topErrors.value.length,
))
const hasErrors = computed(() => errorCount.value > 0)
const isPreview = computed(() => batch.value?.status === 'preview')
const isExpiredByClock = computed(() => {
  if (!isPreview.value || !batch.value?.expires_at) return false
  const ts = parseApiDateTime(batch.value.expires_at).getTime()
  return Number.isFinite(ts) && ts <= Date.now()
})
const isStale = computed(() => Boolean(batch.value) && (
  ['expired', 'conflict'].includes(batch.value.status) || isExpiredByClock.value || Boolean(staleReason.value)
))
const staleBannerText = computed(() => {
  if (staleReason.value) return staleReason.value
  const code = batch.value?.error_code
  if (code && batchErrors[code]) return `${batchErrors[code]}。`
  if (batch.value?.status === 'conflict') {
    return batch.value.kind === 'password_reset'
      ? '从预检到确认期间，目标名单已变更。系统没有执行本次重置。'
      : '从预检到确认期间，目标名单或行政班已变更。系统没有执行本次导入。'
  }
  return batch.value?.kind === 'password_reset'
    ? '预检摘要已过期。系统没有执行本次重置，请重新预检。'
    : '预检摘要已过期。系统没有执行本次导入，请重新预检。'
})
const isFileReuploadable = computed(() => {
  if (!batch.value) return false
  if (batch.value.kind !== 'password_reset') return true
  return batch.value.scope?.selection === 'excel'
})
const repreviewTo = computed(() => {
  const b = batch.value
  if (!b) return area('/accounts')
  const scope = b.scope || {}
  if (b.kind === 'password_reset') {
    const query = { tab: 'reset' }
    if (scope.administrative_class_id) {
      query.scope = 'class'
      query.administrative_class_id = String(scope.administrative_class_id)
    } else if (scope.all_matching) {
      query.scope = 'filter'
      query.mode = 'query'
      if (scope.q) query.q = String(scope.q)
    } else if (scope.selection === 'excel') {
      query.scope = 'filter'
      query.mode = 'file'
    } else {
      return isTeacher.value ? { path: area('/accounts'), query } : '/admin/users'
    }
    return { path: area('/accounts'), query }
  }
  const query = { tab: 'import', kind: b.kind }
  if (scope.administrative_class_id) query.administrative_class_id = String(scope.administrative_class_id)
  if (scope.offering_id) query.offering_id = String(scope.offering_id)
  return { path: area('/accounts'), query }
})
const adminStep = computed(() => {
  const st = batch.value?.status
  if (!st || st === 'preview') return 2
  if (['queued', 'preparing', 'applying'].includes(st)) return 3
  return 4
})
const adminSteps = computed(() => {
  const isReset = batch.value?.kind === 'password_reset'
  return [
    { num: '01', label: isReset ? '选择范围' : '上传名单' },
    { num: '02', label: '核对变更' },
    { num: '03', label: '后台执行' },
    { num: '04', label: isReset ? '下载凭据' : '下载结果' },
  ]
})
const summaryDescriptions = {
  new_accounts: () => '首次登录须修改密码',
  reused_accounts: () => '原密码保留，不覆盖',
  new_classes: () => '按预检档案自动建档',
  memberships: () => '追加至目标行政班',
  filled_departments: () => '仅补全空缺院系',
  enrolled: () => '加入目标教学班',
  already_enrolled: () => '已在教学班名单中',
  unchanged: () => '资料无变动',
  errors: () => (hasErrors.value ? '需修正后重新预检' : '校验通过'),
  selected: () => (batch.value?.scope?.selection === 'excel' ? '上传名单行总数' : '纳入预检范围'),
  eligible: () => '将生成独立随机临时密码',
  skipped: () => '禁用或考试中账号跳过',
  succeeded: () => '已写入结果',
  create_class: () => (isClassArchiveBatch.value ? '按预检档案新建行政班' : '新建教学班'),
}
function summaryUnit(key) {
  if (key === 'errors') return '行'
  if (isClassArchiveBatch.value) return ['create_class', 'new_classes'].includes(key) ? '个' : '行'
  if (key === 'selected' && batch.value?.scope?.selection === 'excel') return '行'
  if (['new_classes', 'create_class'].includes(key)) return '个'
  if (key === 'memberships') return '条'
  return '人'
}
function summaryLabel(key) {
  if (key === 'create_class' && isClassArchiveBatch.value) return '新建行政班'
  if (key === 'selected' && batch.value?.scope?.selection === 'excel') return '名单行'
  return names[key] || key
}
function formatShortTime(value) {
  if (!value) return '—'
  const date = parseApiDateTime(value)
  if (Number.isNaN(date.getTime())) return '—'
  const hh = String(date.getHours()).padStart(2, '0')
  const mm = String(date.getMinutes()).padStart(2, '0')
  return `${date.getMonth() + 1} 月 ${date.getDate()} 日 ${hh}:${mm}`
}
function firstConflictRow(row) {
  const found = rowErrorDetails(row).find(d => d.conflict_with_row != null)
  return found ? found.conflict_with_row : null
}
function jumpToRow(rowNum) {
  if (rowNum == null) return
  rowFilter.value = 'all'
  highlightedRow.value = rowNum
  nextTick(() => {
    const el = document.querySelector(`[data-row-number="${rowNum}"]`)
    el?.scrollIntoView?.({ behavior: 'smooth', block: 'center' })
  })
}
function scrollToRows() {
  document.getElementById('adm-batch-rows')?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
}
const isPreviewOwner = computed(() => Boolean(batch.value && batch.value.actor_id === auth.user?.id))
const showTeacherResetDialog = computed(() => isTeacher.value && batch.value?.kind === 'password_reset' && isPreview.value && isPreviewOwner.value && !hasErrors.value && !isStale.value)
const eligibleCount = computed(() => { const s = batch.value?.summary || {}; return s.eligible ?? s.selected ?? batch.value?.total ?? 0 })
const skippedCount = computed(() => Number(batch.value?.summary?.skipped || 0))
const scopeSummary = computed(() => {
  const b = batch.value
  if (!b) return ''
  if (b.offering) return `${b.offering.name}${b.offering.code ? ` · ${b.offering.code}` : ''}`
  const scope = b.scope || {}
  if (scope.administrative_class_id) return `行政班 #${scope.administrative_class_id}`
  if (scope.all_matching) return `全部匹配学生${scope.q ? `（${scope.q}）` : ''}`
  if (scope.selection === 'excel') return `Excel 名单（${b.total} 行）`
  return `${batchKinds[b.kind] || '本批次'}（${b.total ?? 0} 行）`
})
const visibleItems = computed(() => {
  const items = Array.isArray(batch.value?.items) ? batch.value.items : []
  return rowFilter.value === 'errors' ? items.filter(row => rowErrorDetails(row).length > 0) : items
})
const backHref = computed(() => area(batch.value?.kind === 'password_reset' ? '/accounts?tab=reset' : '/accounts?tab=import'))
const pageTitle = computed(() => {
  if (!batch.value) return ''
  if (isTeacher.value) return isPreview.value ? '名单导入预检' : (batchKinds[batch.value.kind] || '批次详情')
  return batchKinds[batch.value.kind]
})

// TeacherDialog 只在自身渲染时刷新插槽；用不可见字符计数驱动标题，保证密码/原因/勾选时按钮状态即时更新。
const resetTick = ref(0)
watch([password, reason, acknowledged, busy, error], () => { resetTick.value += 1 })
const resetConfirmTitle = computed(() => `确认重置学生密码${'\u200B'.repeat(resetTick.value % 10 + 1)}`)

async function load() {
  clearTimeout(timer)
  const request = ++generation
  try {
    const { data } = await accountAPI.batch(route.params.id, { page: page.value })
    if (request !== generation || disposed) return
    batch.value = data
    if (!busy.value) error.value = ''
    reviewOpen.value = false
    if (showTeacherResetDialog.value && autoOpenedFor !== data.id) {
      autoOpenedFor = data.id
      confirmOpen.value = true
    }
    if (!showTeacherResetDialog.value) confirmOpen.value = false
  }
  catch (e) { if (request === generation && !disposed) error.value = errorMessage(e) }
  if (request === generation && !disposed && ['queued', 'preparing', 'applying'].includes(batch.value?.status)) timer = setTimeout(load, 3000)
}
watch(() => route.params.id, (nextId, prevId) => {
  if (nextId === prevId) return
  page.value = 1
  rowFilter.value = 'all'
  acknowledged.value = false
  password.value = ''
  reason.value = ''
  error.value = ''
  staleReason.value = ''
  highlightedRow.value = null
  reviewOpen.value = false
  confirmOpen.value = false
  autoOpenedFor = null
  batch.value = null
  load()
})
watch(() => [auth.user?.id ?? null, auth.role ?? null], () => {
  clearTimeout(timer)
  password.value = ''
  acknowledged.value = false
  load()
})
onMounted(load)
onUnmounted(() => { disposed = true; clearTimeout(timer); password.value = '' })
async function confirm() {
  if (busy.value || !acknowledged.value || hasErrors.value || isStale.value || batch.value?.status !== 'preview' || !reviewReady.value) return
  if (needsSecondConfirm.value) { reviewOpen.value = true; return }
  await submitConfirm()
}
async function submitConfirm() {
  if (busy.value) return
  reviewOpen.value = false
  busy.value = true; error.value = ''
  try {
    await accountAPI.confirm(batch.value.id, { preview_digest: batch.value.preview_digest, current_password: password.value || null, reason: reason.value || null })
    confirmOpen.value = false
    acknowledged.value = false
    staleReason.value = ''
    await load()
  } catch (e) {
    const code = e?.response?.data?.detail?.code
    if (['PREVIEW_CHANGED', 'PREVIEW_EXPIRED', 'POLICY_CHANGED'].includes(code)) {
      staleReason.value = e?.response?.data?.detail?.message || batchErrors[code]
    }
    error.value = errorMessage(e)
    await load()
  } finally {
    // 敏感值不留存：成功或失败都立即清空当前密码。
    password.value = ''
    busy.value = false
  }
}
function cancelResetDialog() {
  if (busy.value) return
  confirmOpen.value = false
  error.value = ''
  password.value = ''
  acknowledged.value = false
}
function openResetDialog() {
  if (busy.value || !showTeacherResetDialog.value) return
  confirmOpen.value = true
}
async function report() {
  try {
    const filename = hasErrors.value ? '名单修正清单.xlsx' : '名单逐行结果.xlsx'
    downloadBlob((await accountAPI.report(batch.value.id)).data, isTeacher.value ? filename : '名单处理结果.xlsx')
  }
  catch (e) { error.value = errorMessage(e) }
}
function triggerReupload() {
  if (busy.value) return
  reuploadInput.value?.click?.()
}
function triggerAdminReupload() {
  if (busy.value) return
  adminReuploadInput.value?.click?.()
}
async function reupload(event) {
  const file = event?.target?.files?.[0]
  if (!file || busy.value || !batch.value) return
  busy.value = true; error.value = ''
  try {
    let result
    if (batch.value.kind === 'password_reset') {
      const form = new FormData(); form.append('file', file)
      result = await accountAPI.previewResetFile(form)
    } else {
      const form = new FormData(); form.append('kind', batch.value.kind); form.append('file', file)
      if (batch.value.kind === 'administrative_class_students' && batch.value.scope?.administrative_class_id) form.append('administrative_class_id', String(batch.value.scope.administrative_class_id))
      if (batch.value.scope?.offering_id) form.append('offering_id', String(batch.value.scope.offering_id))
      result = await accountAPI.preview(form)
    }
    await router.push(area(`/batches/${result.data.id}`))
  } catch (e) {
    error.value = e.response?.status === 413 ? '名单文件最大 5 MiB，请检查文件大小或代理限制' : errorMessage(e)
  } finally {
    if (event?.target) event.target.value = ''
    busy.value = false
  }
}
function explanation(row) {
  if (!isTeacher.value && row.result?.errors?.length) return row.result.errors.join('；')
  const details = rowErrorTexts(row)
  if (details.length) return details.join('；')
  if (row.result?.message) return row.result.message
  if (row.result?.duplicate) return '重复行，不重复创建'
  return ({ create_class: isClassArchiveBatch.value ? '新建行政班' : '创建班级', create_user: '创建学生账号', reuse_user: '复用现有账号', unchanged: '无变化' })[row.result?.action] || row.status
}
  function rowStatusLabel(row) {
    if (rowErrorDetails(row).length) return '需修正'
    if (['failed', 'error'].includes(row.status)) return '失败'
    if (['skipped', 'skip'].includes(row.status)) return '已跳过'
    if (['succeeded', 'success'].includes(row.status)) return '成功'
  if (row.result?.action) return ({ create_class: '拟建行政班', create_user: '拟新建账号', reuse_user: '复用账号', unchanged: '无变化' })[row.result.action] || '已核对'
  return '已核对'
}
</script>

<template>
  <AppLayout content-mode="list">
    <div :class="isTeacher ? 'batch-page batch-page--teacher ta-page' : 'batch-page'">
      <!-- 教师端 H08/H09 -->
      <template v-if="isTeacher">
        <header class="ta-page-head batch-head">
          <div>
            <RouterLink class="ta-link batch-back" :to="area('/accounts')">← 账号与名单</RouterLink>
            <h1 class="ta-page-title">{{ pageTitle }}</h1>
            <p class="ta-page-sub"><span>账号与名单</span><span class="ta-sep">/</span><span>{{ batch?.kind === 'password_reset' ? '学生密码重置' : '学生及行政归属' }}</span></p>
          </div>
          <div v-if="batch" class="ta-page-actions">
            <button type="button" class="ta-btn ta-btn-ghost" :disabled="busy" @click="report">{{ hasErrors ? '下载修正清单' : '下载逐行结果' }}</button>
          </div>
        </header>

        <p v-if="error" role="alert" class="ta-alert is-danger">{{ error }}</p>
        <template v-if="batch">
          <section v-if="isStale" class="ta-alert is-danger batch-stale-banner" role="alert">
            <strong>{{ batch.kind === 'password_reset' ? '重置预检已失效' : '名单预检已失效' }}</strong>
            <p>{{ staleBannerText }}</p>
            <div class="batch-stale-actions">
              <RouterLink class="ta-btn ta-btn-primary ta-btn-sm" :to="repreviewTo">重新预检</RouterLink>
            </div>
          </section>
          <section v-else-if="hasErrors" class="ta-alert is-danger batch-error-banner" role="alert">
            <strong>预检发现 {{ errorCount }} 行错误</strong>
            <ul v-if="topErrors.length">
              <li v-for="(text, index) in topErrors" :key="`${index}-${text}`">{{ text }}</li>
            </ul>
            <p>尚未写入任何账号。请修正后重新上传预检；存在错误行时整批不可执行。</p>
          </section>
          <section v-else-if="batch.error_code" class="ta-alert is-danger" role="alert">{{ batchErrors[batch.error_code] || '任务未完成，请核对结果并联系系统维护人员' }}。</section>

          <p v-if="batch.offering" class="batch-context">目标教学班：{{ batch.offering.name }}<span v-if="batch.offering.code">（{{ batch.offering.code }}）</span><span v-if="batch.offering.read_only"> · 只读</span></p>
          <p v-if="batch.status === 'preparing'" class="ta-help" role="status">已准备 {{ batch.prepared }} 份凭据，尚未代表账号已创建。</p>

          <div class="batch-summary-line" role="status">
            <span>上传 <strong>{{ batch.total }}</strong> 行</span>
            <span :class="{ 'is-danger': hasErrors }">错误 <strong>{{ errorCount }}</strong> 行</span>
            <template v-for="[key, value] in summary" :key="key">
              <span v-if="!['errors', 'selected'].includes(key) && !(batch.progress && ['succeeded', 'skipped'].includes(key) && batch.kind === 'password_reset')">{{ summaryLabel(key) }}：<strong>{{ value }}</strong></span>
            </template>
            <span v-if="batch.status === 'succeeded'">已写入 <strong>{{ batch.total - errorCount }}</strong> 行</span>
            <span v-else-if="!hasErrors && isPreview">已写入 <strong>0</strong> 行</span>
          </div>
          <p v-if="batch.progress?.pending" class="ta-help" role="status">
            {{ ['failed', 'partially_succeeded'].includes(batch.status) ? '未执行' : '待执行' }}：{{ batch.progress.pending }}
          </p>

          <CredentialExportPanel v-if="['succeeded', 'partially_succeeded'].includes(batch.status) && batch.kind !== 'classes'" :batch-id="batch.id" :deliveries="batch.credentials || []" />

          <!-- H09：密码重置预检成功后的确认（单层 TeacherDialog，默认焦点取消，绝不显示真实密码） -->
          <section v-if="showTeacherResetDialog && !confirmOpen" class="ta-panel batch-reset-reopen">
            <div>
              <h2>重置预检已通过</h2>
              <p>目标范围：{{ scopeSummary }}。执行前需复核当前密码、填写原因并确认影响范围。</p>
            </div>
            <button type="button" class="ta-btn ta-btn-primary" :disabled="busy" @click="openResetDialog">打开确认窗口</button>
          </section>

          <!-- H08：零错且未失效才允许确认；有错误时确认区折叠且不渲染密码输入 -->
          <section v-if="isPreview && isPreviewOwner && !isStale && batch.kind !== 'password_reset'" class="ta-panel batch-confirm-panel">
            <template v-if="!hasErrors">
              <h2>确认执行本批次</h2>
              <p class="ta-help">零错误预检通过。执行后按预检结果写入账号、行政归属与名单；已有账号的密码不会被覆盖。</p>
              <form class="batch-confirm-form" @submit.prevent="confirm">
                <template v-if="needsReview">
                  <label class="ta-field"><span>{{ reasonLabel }} *</span><textarea v-model="reason" class="ta-textarea" maxlength="500" required :disabled="busy" rows="2" /></label>
                  <label class="ta-field"><span>{{ passwordLabel }} *</span><input v-model="password" class="ta-input" type="password" autocomplete="current-password" required :disabled="busy" /></label>
                </template>
                <label class="teacher-ack"><input v-model="acknowledged" type="checkbox" required :disabled="busy" /> 我已核对本批次 {{ batch.total }} 行及上述影响</label>
                <p v-if="error" role="alert" class="ta-error">{{ error }}</p>
                <button type="submit" class="ta-btn ta-btn-primary" :disabled="busy || !acknowledged || hasErrors || isStale || !reviewReady">{{ busy ? '正在确认…' : '确认并后台执行' }}</button>
              </form>
            </template>
            <details v-else class="batch-confirm-collapsed">
              <summary>确认执行本批次（存在错误行，暂不可执行）</summary>
              <p class="ta-help">请先按上方错误修正并重新上传预检；确认区已折叠，不提供密码输入与执行按钮。</p>
            </details>
          </section>
          <section v-else-if="isPreview && isPreviewOwner && !isStale && batch.kind === 'password_reset' && hasErrors" class="ta-panel batch-confirm-panel">
            <details class="batch-confirm-collapsed">
              <summary>确认重置学生密码（存在错误行，暂不可执行）</summary>
              <p class="ta-help">请先修正错误并重新上传预检；确认区已折叠，不提供密码输入与执行按钮。</p>
            </details>
          </section>

          <section class="batch-results">
            <div class="batch-results-head">
              <div class="batch-filter-tabs" role="tablist" aria-label="预检行筛选">
                <button type="button" role="tab" :aria-selected="rowFilter === 'all'" :class="{ 'is-active': rowFilter === 'all' }" @click="rowFilter = 'all'">全部行 {{ batch.total }}</button>
                <button type="button" role="tab" :aria-selected="rowFilter === 'errors'" :class="{ 'is-active': rowFilter === 'errors' }" @click="rowFilter = 'errors'">仅看错误 {{ errorCount }}</button>
              </div>
              <div class="batch-results-actions">
                <button type="button" class="ta-btn ta-btn-ghost ta-btn-sm" :disabled="busy" @click="load">刷新状态</button>
              </div>
            </div>
            <div v-if="!visibleItems.length" class="ta-empty">
              <strong>{{ rowFilter === 'errors' ? '当前页没有错误行' : '当前没有预检明细' }}</strong>
              <p v-if="rowFilter === 'errors' && hasErrors">错误行可能在其他页，请下载修正清单查看全部。</p>
            </div>
            <div v-else class="ta-table-wrap">
              <table class="ta-table batch-table">
                <thead><tr><th scope="col">行号</th><th scope="col">学号 / 班级</th><th scope="col">姓名 / 名称</th><th scope="col">行政班</th><th scope="col">预检结果</th></tr></thead>
                <tbody>
                  <tr v-for="row in visibleItems" :key="row.row_number" :class="{ 'is-error': rowErrorDetails(row).length }">
                    <td class="ta-mono">{{ row.row_number }}</td>
                    <td class="ta-mono">{{ row.data.student_no || row.data.class_code || '—' }}</td>
                    <td>{{ row.data.real_name || row.data.class_name || '—' }}</td>
                    <td>{{ row.data.class_code || row.data.class_name || '—' }}</td>
                    <td>
                      <div class="batch-row-result">
          <span class="ta-badge" :class="rowErrorDetails(row).length ? 'is-danger' : ['failed', 'error'].includes(row.status) ? 'is-danger' : ['skipped', 'skip'].includes(row.status) ? 'is-warn' : ['succeeded', 'success'].includes(row.status) ? 'is-green' : ''">{{ rowStatusLabel(row) }}</span>
                        <p v-if="rowErrorTexts(row).length" class="batch-row-errors"><span v-for="(text, index) in rowErrorTexts(row)" :key="index">{{ text }}</span></p>
                        <p v-else>{{ explanation(row) }}</p>
                      </div>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <TeacherPagination :current-page="page" :page-count="Math.max(1, Math.ceil(batch.total / 20))" :total="batch.total" :page-size="20" @change="page = $event; load()" />
          </section>

          <div class="batch-bottom-actions">
            <RouterLink class="ta-link" :to="backHref">返回修改导入范围</RouterLink>
            <div class="batch-reupload">
              <input ref="reuploadInput" class="sr-only" type="file" accept=".xlsx" aria-label="重新上传名单文件" @change="reupload" />
              <button type="button" class="ta-btn ta-btn-primary" :disabled="busy" @click="triggerReupload">{{ busy ? '正在上传…' : '重新上传文件' }}</button>
            </div>
          </div>
        </template>
        <p v-else role="status" class="ta-help">正在加载批次…</p>

        <TeacherDialog v-if="showTeacherResetDialog || confirmOpen" :model-value="confirmOpen" :title="resetConfirmTitle" size="confirm" :busy="busy" :close-on-backdrop="!busy" @update:model-value="value => { if (!value) cancelResetDialog() }">
          <div v-if="batch" class="reset-confirm-body">
            <dl class="reset-scope-list">
              <div><dt>目标范围</dt><dd>{{ scopeSummary }}</dd></div>
              <div><dt>本次影响</dt><dd>已核对的 {{ eligibleCount }} 名学生<span v-if="skippedCount">（跳过 {{ skippedCount }} 人）</span></dd></div>
            </dl>
            <div class="ta-alert is-danger reset-warning">执行后旧密码将失效。请确认本批次名单和发放渠道。</div>
            <form id="teacher-reset-confirm-form" class="batch-confirm-form" @submit.prevent="confirm">
              <label class="ta-field"><span>{{ reasonLabel }} *</span><textarea v-model="reason" class="ta-textarea" rows="2" maxlength="500" required :disabled="busy" placeholder="请填写本次重置原因" /></label>
              <label class="ta-field"><span>{{ passwordLabel }} *</span><input v-model="password" class="ta-input" type="password" autocomplete="current-password" required :disabled="busy" placeholder="请输入当前密码" /></label>
              <label class="teacher-ack"><input v-model="acknowledged" type="checkbox" :disabled="busy" /> 我已核对本次操作的学生名单与影响范围</label>
              <p v-if="error" role="alert" class="ta-error">{{ error }}</p>
            </form>
            <p class="ta-help">范围由预检锁定，执行时不可更改；页面不会显示或保存学生的新密码。</p>
          </div>
          <template #footer>
            <button type="button" class="ta-btn ta-btn-ghost" data-cancel :disabled="busy" @click="cancelResetDialog">取消</button>
            <button type="submit" form="teacher-reset-confirm-form" class="ta-btn ta-btn-primary" :disabled="busy || !acknowledged || isStale || !reviewReady">{{ busy ? '正在确认…' : '确认执行' }}</button>
          </template>
        </TeacherDialog>

        <div v-if="reviewOpen" class="review-dialog-backdrop" @click.self="reviewOpen = false">
          <section role="dialog" aria-modal="true" aria-labelledby="review-dialog-title" class="review-dialog ta-dialog is-form" style="display:block">
            <h2 id="review-dialog-title">确认执行本批次</h2>
            <p>本次将创建 <strong>{{ newClassCount }}</strong> 个行政班、新建 <strong>{{ newAccountCount }}</strong> 个学生账号、复用 <strong>{{ reusedAccountCount }}</strong> 个已有账号。</p>
            <p class="account-muted">执行后按预检结果写入账号、行政归属与名单；已有账号的密码不会被覆盖。请再次核对无误后执行。</p>
            <div class="review-dialog-actions">
              <button type="button" class="ta-btn ta-btn-ghost" :disabled="busy" @click="reviewOpen = false">返回核对</button>
              <button type="button" class="ta-btn ta-btn-primary" :disabled="busy" @click="submitConfirm">确认执行</button>
            </div>
          </section>
        </div>
      </template>

      <!-- 管理员 AD07/AD08/AD12/AD75/AD78 -->
      <template v-else>
        <div class="ws-page account-page--admin bd-admin">
          <p v-if="!batch && error" role="alert" class="ws-alert is-danger">{{ error }}</p>
          <p v-if="!batch && !error" role="status" class="ws-muted">正在加载批次…</p>

          <template v-else-if="batch">
            <!-- AD75: 预检摘要已过期或范围已变化 -->
            <template v-if="isStale">
              <header class="ws-page-head bd-head">
                <div>
                  <h1 class="ws-page-title">{{ batch.kind === 'password_reset' ? '重置预览已失效' : '名单预检已失效' }}</h1>
                  <p class="ws-page-sub bd-sub">
                    <RouterLink class="ws-link" :to="area('/accounts?tab=batches')">
                      <AppIcon name="back" :size="14" aria-hidden="true" />
                      批次记录
                    </RouterLink>
                  </p>
                </div>
              </header>

              <p class="ws-alert is-danger" role="alert">{{ staleBannerText }}</p>

              <div class="bd-summary-strip" role="status">
                <span>原预览 <strong class="ws-mono">{{ batch.total }}</strong> {{ batch.kind === 'password_reset' ? '人' : '行' }}</span>
                <span>{{ batch.kind === 'password_reset' ? '实际重置' : '实际写入' }} <strong class="ws-mono">0</strong> {{ isClassArchiveBatch ? '个' : '人' }}</span>
                <span>凭据 <strong class="ws-mono">0</strong> 份</span>
              </div>

              <section class="bd-readonly-scope" aria-labelledby="bd-stale-scope-title">
                <div class="bd-section-head">
                  <h2 id="bd-stale-scope-title" class="ws-section-title">原预检范围</h2>
                  <span class="ws-muted bd-readonly-tag">只读</span>
                </div>
                <dl class="bd-kv">
                  <div>
                    <dt>操作类型</dt>
                    <dd>{{ batchKinds[batch.kind] || batch.kind }}</dd>
                  </div>
                  <div>
                    <dt>目标范围</dt>
                    <dd>{{ scopeSummary }}</dd>
                  </div>
                  <div v-if="batch.offering">
                    <dt>目标教学班</dt>
                    <dd>{{ batch.offering.name }}<span v-if="batch.offering.code">（{{ batch.offering.code }}）</span></dd>
                  </div>
                  <div>
                    <dt>预检时间</dt>
                    <dd class="ws-mono">{{ formatShortTime(batch.created_at) }}</dd>
                  </div>
                  <div v-if="batch.expires_at">
                    <dt>有效截止</dt>
                    <dd class="ws-mono">{{ formatDateTime(batch.expires_at) }}</dd>
                  </div>
                </dl>
              </section>

              <div class="bd-bottom-bar">
                <RouterLink class="ws-link" :to="area('/accounts?tab=batches')">返回批次记录</RouterLink>
                <RouterLink class="ws-btn ws-btn-primary" :to="repreviewTo">重新预检</RouterLink>
              </div>
            </template>

            <!-- AD07 & AD78: 有错误行，整批阻止，不渲染密码与确认控件 -->
            <template v-else-if="isPreview && hasErrors">
              <header class="ws-page-head bd-head">
                <div>
                  <h1 class="ws-page-title">
                    <span class="bd-title-desktop">{{ batch.kind === 'password_reset' ? '重置预检' : '名单预检' }} · 有 {{ errorCount }} 行错误</span>
                    <span class="bd-title-mobile">{{ batch.kind === 'password_reset' ? '重置预检' : '名单预检' }}</span>
                  </h1>
                  <p class="ws-page-sub bd-sub">
                    <RouterLink class="ws-link" :to="area('/accounts?tab=batches')">
                      <AppIcon name="back" :size="14" aria-hidden="true" />
                      名单与批次
                    </RouterLink>
                    <span class="ws-muted">{{ scopeSummary }}</span>
                  </p>
                </div>
                <div class="ws-page-actions bd-head-actions-desktop">
                  <button type="button" class="ws-btn" :disabled="busy" @click="report">下载修正清单</button>
                </div>
              </header>

              <p v-if="error" role="alert" class="ws-alert is-danger">{{ error }}</p>

              <section class="ws-alert is-danger bd-error-callout" role="alert">
                <ul v-if="topErrors.length" class="bd-error-list">
                  <li v-for="(text, index) in topErrors" :key="`${index}-${text}`"><strong>{{ text }}</strong></li>
                </ul>
                <p>请先核对学籍信息。{{ batch.kind === 'password_reset' ? '当前没有重置任何账号。' : '当前没有写入任何账号。' }}存在错误行时整批不可执行。</p>
              </section>

              <div class="bd-summary-strip" role="status">
                <span>上传 <strong class="ws-mono">{{ batch.total }}</strong> 行</span>
                <span class="is-danger">错误 <strong class="ws-mono">{{ errorCount }}</strong> 行</span>
                <template v-for="[key, value] in summary" :key="key">
                  <span v-if="key !== 'errors' && key !== 'selected'">{{ summaryLabel(key) }}：<strong class="ws-mono">{{ value }}</strong></span>
                </template>
                <span>实际写入 <strong class="ws-mono">0</strong> {{ isClassArchiveBatch ? '个' : '人' }}</span>
              </div>

              <section class="bd-rows-section" aria-label="预检明细">
                <div class="bd-rows-head">
                  <div class="ws-tabs bd-filter-tabs" role="tablist" aria-label="预检行筛选">
                    <button type="button" role="tab" class="ws-tab" :class="{ 'is-active': rowFilter === 'all' }" :aria-selected="rowFilter === 'all'" @click="rowFilter = 'all'">
                      全部行 <span class="ws-mono">{{ batch.total }}</span>
                    </button>
                    <button type="button" role="tab" class="ws-tab" :class="{ 'is-active': rowFilter === 'errors' }" :aria-selected="rowFilter === 'errors'" @click="rowFilter = 'errors'">
                      仅看错误 <span class="ws-mono">{{ errorCount }}</span>
                    </button>
                  </div>
                  <button type="button" class="ws-btn ws-btn-sm bd-refresh-inline" :disabled="busy" @click="load">刷新状态</button>
                </div>

                <div v-if="!visibleItems.length" class="ws-empty">
                  <strong>{{ rowFilter === 'errors' ? '当前页没有错误行' : '暂无预检明细' }}</strong>
                  <p v-if="rowFilter === 'errors' && hasErrors">错误行可能位于其他页，请下载修正清单查看全部。</p>
                </div>
                <template v-else>
                  <div class="ws-table-wrap bd-desktop-table">
                    <table class="ws-table">
                      <thead>
                        <tr>
                          <th scope="col" class="bd-col-rownum">原始行号</th>
                          <th scope="col">学号 / 班级</th>
                          <th scope="col">姓名 / 名称</th>
                          <th scope="col">行政班</th>
                          <th scope="col">预检结果</th>
                        </tr>
                      </thead>
                      <tbody>
                        <tr
                          v-for="row in visibleItems"
                          :key="row.row_number"
                          :data-row-number="row.row_number"
                          :class="{ 'is-error': rowErrorDetails(row).length, 'is-highlight': highlightedRow === row.row_number }"
                        >
                          <td class="is-numeric">{{ row.row_number }}</td>
                          <td class="is-numeric">{{ row.data.student_no || row.data.class_code || '—' }}</td>
                          <td>{{ row.data.real_name || row.data.class_name || '—' }}</td>
                          <td>{{ row.data.class_name || row.data.class_code || '—' }}</td>
                          <td>
                            <span :class="{ 'bd-err-text': rowErrorDetails(row).length }">{{ rowErrorTexts(row).length ? rowErrorTexts(row).join('；') : explanation(row) }}</span>
                          </td>
                        </tr>
                      </tbody>
                    </table>
                  </div>

                  <ul class="bd-mobile-list" aria-label="预检行明细">
                    <li
                      v-for="row in visibleItems"
                      :key="`${row.row_number}-m`"
                      :data-row-number="row.row_number"
                      class="bd-mobile-card"
                      :class="{ 'is-highlight': highlightedRow === row.row_number }"
                    >
                      <h3 class="bd-mobile-card-title">第 {{ row.row_number }} 行 &nbsp; {{ row.data.real_name || row.data.class_name || '—' }}</h3>
                      <dl class="bd-kv">
                        <div>
                          <dt>学号 / 编码</dt>
                          <dd class="ws-mono">{{ row.data.student_no || row.data.class_code || '—' }}</dd>
                        </div>
                        <div v-if="row.data.class_name || row.data.class_code">
                          <dt>行政班</dt>
                          <dd>{{ row.data.class_name || row.data.class_code }}</dd>
                        </div>
                        <div>
                          <dt>行内结果</dt>
                          <dd :class="{ 'bd-err-text': rowErrorDetails(row).length }">
                            {{ rowErrorTexts(row).length ? rowErrorTexts(row).join('；') : explanation(row) }}
                          </dd>
                        </div>
                      </dl>
                      <button
                        v-if="firstConflictRow(row) != null"
                        type="button"
                        class="ws-link bd-conflict-jump"
                        @click="jumpToRow(firstConflictRow(row))"
                      >
                        对照第 {{ firstConflictRow(row) }} 行
                        <AppIcon name="chevron-right" :size="14" aria-hidden="true" />
                      </button>
                    </li>
                  </ul>
                  <p class="ws-alert bd-mobile-note">请更正后重新上传。暂未创建或修改任何账号。</p>
                </template>

                <WsPagination
                  v-if="batch.total > 20"
                  :page="page"
                  :page-size="20"
                  :show-page-size="false"
                  :total="batch.total"
                  aria-label="预检明细分页"
                  @change="next => { page = next; load() }"
                />
              </section>

              <input ref="adminReuploadInput" class="ws-sr-only" type="file" accept=".xlsx" aria-label="重新上传名单文件" @change="reupload" />
              <div class="bd-bottom-bar bd-bottom-sticky">
                <RouterLink class="ws-link bd-back-desktop" :to="repreviewTo">返回修改导入范围</RouterLink>
                <button type="button" class="ws-btn bd-dl-mobile" :disabled="busy" @click="report">下载清单</button>
                <button v-if="isFileReuploadable" type="button" class="ws-btn ws-btn-primary" :disabled="busy" @click="triggerAdminReupload">
                  {{ busy ? '正在上传…' : '重新上传并预检' }}
                </button>
                <RouterLink v-else class="ws-btn ws-btn-primary" :to="repreviewTo">重新选择范围</RouterLink>
              </div>
            </template>

            <!-- AD08 & AD12: 零错误预检，等待确认 -->
            <template v-else-if="isPreview">
              <header class="ws-page-head bd-head">
                <div>
                  <h1 class="ws-page-title">{{ batch.kind === 'password_reset' ? '重置预检 · 等待确认' : '名单预检 · 等待确认' }}</h1>
                  <p class="ws-page-sub bd-sub">
                    <RouterLink class="ws-link" :to="area('/accounts?tab=batches')">
                      <AppIcon name="back" :size="14" aria-hidden="true" />
                      名单与批次
                    </RouterLink>
                    <span class="ws-muted">{{ scopeSummary }}</span>
                  </p>
                </div>
              </header>

              <ol class="bd-stepper" aria-label="批次执行步骤">
                <li
                  v-for="(step, idx) in adminSteps"
                  :key="step.num"
                  :class="{ 'is-done': idx + 1 < adminStep, 'is-active': idx + 1 === adminStep }"
                >
                  <AppIcon v-if="idx + 1 < adminStep" name="check" :size="15" aria-hidden="true" />
                  <span v-else class="ws-mono">{{ step.num }}</span>
                  <span>{{ step.label }}</span>
                </li>
              </ol>

              <p v-if="error" role="alert" class="ws-alert is-danger">{{ error }}</p>
              <p v-if="batch.offering" class="ws-help">
                目标教学班：{{ batch.offering.name }}<span v-if="batch.offering.code">（{{ batch.offering.code }}）</span><span v-if="batch.offering.read_only"> · 只读</span>
              </p>

              <div class="bd-two-col">
                <section class="bd-main" aria-labelledby="bd-scope-title">
                  <h2 id="bd-scope-title" class="ws-section-title bd-section-title">核对操作范围</h2>

                  <div class="bd-summary-strip bd-summary-compact" role="status">
                    <span v-for="[key, value] in summary" :key="key">
                      {{ summaryLabel(key) }}：<strong class="ws-mono">{{ value }}</strong>
                    </span>
                  </div>

                  <div class="ws-table-wrap">
                    <table class="ws-table">
                      <thead>
                        <tr>
                          <th scope="col">变化</th>
                          <th scope="col">数量</th>
                          <th scope="col">说明</th>
                        </tr>
                      </thead>
                      <tbody>
                        <tr v-for="[key, value] in summary" :key="`${key}-row`">
                          <td>{{ summaryLabel(key) }}</td>
                          <td class="is-numeric">{{ value }} {{ summaryUnit(key) }}</td>
                          <td class="ws-muted">{{ summaryDescriptions[key] ? summaryDescriptions[key]() : '—' }}</td>
                        </tr>
                      </tbody>
                    </table>
                  </div>

                  <button type="button" class="ws-link bd-jump-rows" @click="scrollToRows">
                    查看逐行结果
                    <AppIcon name="chevron-right" :size="14" aria-hidden="true" />
                  </button>

                  <p class="ws-alert" :class="batch.kind === 'password_reset' ? 'is-danger' : 'bd-neutral-note'">
                    {{ batch.kind === 'password_reset'
                      ? '执行后会撤销目标学生的旧登录，学生需使用临时密码重新设置个人密码。页面不展示任何真实密码。'
                      : '本批次不移出任何原有成员。已有账号的密码保留不变；有错误行时整批不执行。' }}
                  </p>
                </section>

                <aside class="bd-rail" aria-labelledby="bd-confirm-title">
                  <h2 id="bd-confirm-title" class="ws-section-title bd-section-title">确认本批次</h2>
                  <form v-if="isPreviewOwner" class="bd-confirm-form" @submit.prevent="confirm">
                    <template v-if="needsReview">
                      <div class="ws-field">
                        <label for="adm-batch-reason">{{ reasonLabel }} *</label>
                        <textarea
                          id="adm-batch-reason"
                          v-model="reason"
                          class="ws-textarea"
                          rows="3"
                          maxlength="500"
                          required
                          :disabled="busy"
                          :placeholder="batch.kind === 'password_reset' ? '如：学生已核实身份，申请补发凭据。' : '说明本次操作原因'"
                        />
                      </div>
                      <div class="ws-field">
                        <label for="adm-batch-pwd">{{ passwordLabel }} *</label>
                        <input
                          id="adm-batch-pwd"
                          v-model="password"
                          class="ws-input"
                          type="password"
                          autocomplete="current-password"
                          required
                          :disabled="busy"
                          placeholder="请验证管理员身份"
                          @keydown.enter.prevent
                        />
                      </div>
                    </template>

                    <label class="bd-ack">
                      <input v-model="acknowledged" type="checkbox" required :disabled="busy" />
                      <span>我已核对本批次 {{ batch.total }} 行及上述影响</span>
                    </label>

                    <button
                      type="submit"
                      class="ws-btn"
                      :class="batch.kind === 'password_reset' ? 'ws-btn-danger' : 'ws-btn-primary'"
                      :disabled="busy || !acknowledged || hasErrors || !reviewReady"
                    >
                      {{ busy ? '正在确认…' : '确认并后台执行' }}
                    </button>

                    <p v-if="batch.expires_at" class="ws-help">
                      预检有效至 <span class="ws-mono">{{ formatDateTime(batch.expires_at) }}</span>，过期后需重新预检。
                    </p>
                    <p class="ws-help">提交后仅生成一个后台任务；完成后仅本次操作人可再次验证身份下载临时凭据。</p>
                  </form>
                  <p v-else class="ws-alert bd-neutral-note">
                    仅批次发起人可确认执行本批次，当前为只读查看。
                  </p>
                </aside>
              </div>

              <section id="adm-batch-rows" class="bd-rows-section bd-rows-spaced" aria-labelledby="bd-rows-title">
                <div class="bd-rows-head">
                  <h2 id="bd-rows-title" class="ws-section-title">逐行结果</h2>
                  <div class="bd-rows-actions">
                    <button type="button" class="ws-btn ws-btn-sm" :disabled="busy" @click="report">下载逐行结果</button>
                    <button type="button" class="ws-btn ws-btn-sm" :disabled="busy" @click="load">刷新状态</button>
                  </div>
                </div>
                <div class="ws-table-wrap">
                  <table class="ws-table is-stackable">
                    <thead>
                      <tr>
                        <th scope="col" class="bd-col-rownum">行号</th>
                        <th scope="col">学号 / 班级</th>
                        <th scope="col">姓名 / 名称</th>
                        <th scope="col">结果</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr v-for="row in batch.items" :key="row.row_number">
                        <td data-label="行号" class="is-numeric">{{ row.row_number }}</td>
                        <td data-label="学号 / 班级" class="is-numeric">{{ row.data.student_no || row.data.class_code || '—' }}</td>
                        <td data-label="姓名 / 名称">{{ row.data.real_name || row.data.class_name || '—' }}</td>
                        <td data-label="结果">{{ explanation(row) }}</td>
                      </tr>
                    </tbody>
                  </table>
                </div>
                <WsPagination
                  v-if="batch.total > 20"
                  :page="page"
                  :page-size="20"
                  :show-page-size="false"
                  :total="batch.total"
                  aria-label="逐行结果分页"
                  @change="next => { page = next; load() }"
                />
              </section>
            </template>

            <!-- 执行中 / 已完成 / 部分完成 / 失败 -->
            <template v-else>
              <header class="ws-page-head bd-head">
                <div>
                  <h1 class="ws-page-title">{{ batchKinds[batch.kind] || '批次详情' }}</h1>
                  <p class="ws-page-sub bd-sub" role="status">
                    <RouterLink class="ws-link" :to="area('/accounts?tab=batches')">
                      <AppIcon name="back" :size="14" aria-hidden="true" />
                      批次记录
                    </RouterLink>
                    <span>{{ batchStatuses[batch.status] || batch.status }}</span>
                    <span v-if="batch.status === 'preparing'" class="ws-muted">· 已准备 {{ batch.prepared }} 份凭据，尚未代表账号已创建</span>
                  </p>
                </div>
                <div class="ws-page-actions">
                  <button type="button" class="ws-btn" :disabled="busy" @click="report">下载结果清单</button>
                  <button type="button" class="ws-btn" :disabled="busy" @click="load">刷新状态</button>
                </div>
              </header>

              <ol class="bd-stepper" aria-label="批次执行步骤">
                <li
                  v-for="(step, idx) in adminSteps"
                  :key="step.num"
                  :class="{ 'is-done': idx + 1 < adminStep, 'is-active': idx + 1 === adminStep }"
                >
                  <AppIcon v-if="idx + 1 < adminStep" name="check" :size="15" aria-hidden="true" />
                  <span v-else class="ws-mono">{{ step.num }}</span>
                  <span>{{ step.label }}</span>
                </li>
              </ol>

              <p v-if="error" role="alert" class="ws-alert is-danger">{{ error }}</p>
              <p v-if="batch.error_code" role="alert" class="ws-alert is-danger">{{ batchErrors[batch.error_code] || '任务未完成，请核对结果并联系系统维护人员' }}。</p>
              <p v-if="batch.offering" class="ws-help">
                目标教学班：{{ batch.offering.name }}<span v-if="batch.offering.code">（{{ batch.offering.code }}）</span><span v-if="batch.offering.read_only"> · 只读</span>
              </p>

              <div class="bd-summary-strip" role="status">
                <span v-for="[key, value] in summary" :key="key">
                  {{ summaryLabel(key) }}：<strong class="ws-mono">{{ value }}</strong>
                </span>
                <span v-if="batch.progress?.pending">
                  {{ ['failed', 'partially_succeeded'].includes(batch.status) ? '未执行' : '待执行' }}：<strong class="ws-mono">{{ batch.progress.pending }}</strong>
                </span>
              </div>

              <div
                v-if="['succeeded', 'partially_succeeded'].includes(batch.status) && !['classes', 'administrative_classes'].includes(batch.kind)"
                class="bd-cred-section adm-cred-embed"
              >
                <CredentialExportPanel :batch-id="batch.id" :deliveries="batch.credentials || []" />
              </div>

              <section id="adm-batch-rows" class="bd-rows-section" aria-labelledby="bd-done-rows-title">
                <div class="bd-rows-head">
                  <h2 id="bd-done-rows-title" class="ws-section-title">逐行结果</h2>
                  <div v-if="hasErrors" class="ws-tabs bd-filter-tabs" role="tablist" aria-label="结果行筛选">
                    <button type="button" role="tab" class="ws-tab" :class="{ 'is-active': rowFilter === 'all' }" :aria-selected="rowFilter === 'all'" @click="rowFilter = 'all'">全部行 {{ batch.total }}</button>
                    <button type="button" role="tab" class="ws-tab" :class="{ 'is-active': rowFilter === 'errors' }" :aria-selected="rowFilter === 'errors'" @click="rowFilter = 'errors'">仅看错误 {{ errorCount }}</button>
                  </div>
                </div>
                <div class="ws-table-wrap">
                  <table class="ws-table is-stackable">
                    <thead>
                      <tr>
                        <th scope="col" class="bd-col-rownum">行号</th>
                        <th scope="col">学号 / 班级</th>
                        <th scope="col">姓名 / 名称</th>
                        <th scope="col">状态</th>
                        <th scope="col">结果</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr v-for="row in visibleItems" :key="row.row_number" :class="{ 'is-error': rowErrorDetails(row).length }">
                        <td data-label="行号" class="is-numeric">{{ row.row_number }}</td>
                        <td data-label="学号 / 班级" class="is-numeric">{{ row.data.student_no || row.data.class_code || '—' }}</td>
                        <td data-label="姓名 / 名称">{{ row.data.real_name || row.data.class_name || '—' }}</td>
                        <td data-label="状态">
                          <span
                            class="ws-badge"
                            :class="rowErrorDetails(row).length || ['failed', 'error'].includes(row.status) ? 'is-danger' : ['skipped', 'skip'].includes(row.status) ? 'is-warning' : ['succeeded', 'success'].includes(row.status) ? 'is-primary' : ''"
                          >
                            {{ rowStatusLabel(row) }}
                          </span>
                        </td>
                        <td data-label="结果">{{ explanation(row) }}</td>
                      </tr>
                    </tbody>
                  </table>
                </div>
                <WsPagination
                  v-if="batch.total > 20"
                  :page="page"
                  :page-size="20"
                  :show-page-size="false"
                  :total="batch.total"
                  aria-label="逐行结果分页"
                  @change="next => { page = next; load() }"
                />
              </section>
            </template>
          </template>

          <WsDialog
            :model-value="reviewOpen"
            title="确认执行本批次"
            size="confirm"
            danger
            :busy="busy"
            :close-on-backdrop="false"
            @update:model-value="value => { if (!value && !busy) reviewOpen = false }"
          >
            <div class="review-dialog bd-review-body">
              <p>
                本次将创建 <strong class="ws-mono">{{ newClassCount }}</strong> 个行政班、新建
                <strong class="ws-mono">{{ newAccountCount }}</strong> 个学生账号、复用
                <strong class="ws-mono">{{ reusedAccountCount }}</strong> 个已有账号。
              </p>
              <p class="ws-help">执行后按预检结果写入账号、行政归属与名单；已有账号的密码不会被覆盖。请再次核对无误后执行。</p>
            </div>
            <template #footer>
              <button type="button" class="ws-btn" data-cancel :disabled="busy" @click="reviewOpen = false">返回核对</button>
              <button type="button" class="ws-btn ws-btn-primary" :disabled="busy" @click="submitConfirm">确认执行</button>
            </template>
          </WsDialog>
        </div>
      </template>
    </div>
  </AppLayout>
</template>

<style scoped>
.review-dialog-backdrop { position: fixed; inset: 0; z-index: 1100; display: grid; place-items: center; padding: var(--space-4); background: color-mix(in oklch, var(--fg) 35%, transparent); }
.review-dialog { width: min(100%, 520px); max-height: 90vh; overflow: auto; padding: var(--space-6); border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--surface); box-shadow: var(--shadow-lg); }
.review-dialog h2 { margin: 0 0 var(--space-3); font-size: var(--text-xl); }
.review-dialog p { margin: 0 0 var(--space-3); line-height: 1.65; }
.review-dialog p strong { font-family: var(--font-mono); color: var(--fg); }
.review-dialog-actions { display: flex; justify-content: flex-end; gap: var(--space-2); margin-top: var(--space-4); }

/* 教师端 H08/H09：仅 .batch-page--teacher 生效。 */
.batch-page--teacher { display: flex; flex-direction: column; gap: 18px; }
.batch-page--teacher .batch-head { margin-bottom: 0; }
.batch-back { width: fit-content; margin-bottom: 6px; padding: 0; border: 0; background: transparent; font-size: 13px; }
.batch-page--teacher .ta-alert { margin: 0; }
.batch-stale-banner strong { display: block; margin-bottom: 6px; font-size: 14px; }
.batch-stale-banner p { margin: 0 0 10px; font-size: 13px; line-height: 1.7; }
.batch-stale-actions { display: flex; align-items: center; gap: 10px; }
.batch-error-banner strong { display: block; margin-bottom: 6px; font-size: 14px; }
.batch-error-banner ul { margin: 0 0 8px; padding-left: 20px; line-height: 1.85; }
.batch-error-banner li { font-weight: 500; }
.batch-error-banner p { margin: 0; font-size: 12.5px; line-height: 1.7; opacity: .9; }
.batch-context { margin: 0; color: #37433f; font-size: 13px; }
.batch-summary-line { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 22px; padding: 11px 0; border-block: 1px solid #e1e4df; color: #495a54; font-size: 13.5px; }
.batch-summary-line strong { color: #222a29; font-family: "JetBrains Mono", Consolas, monospace; font-size: 14px; }
.batch-summary-line .is-danger, .batch-summary-line .is-danger strong { color: #a23e33; }
.batch-page--teacher .ta-panel { padding: 18px 20px; }
.batch-page--teacher .ta-panel h2 { margin: 0 0 8px; color: #222a29; font: 600 19px/1.35 Georgia, "Noto Serif SC", "SimSun", serif; }
.batch-reset-reopen { display: flex; align-items: center; justify-content: space-between; gap: 18px; border-left: 3px solid #136548; background: #f4f8f4; }
.batch-reset-reopen p { margin: 0; color: #495a54; font-size: 13px; line-height: 1.7; }
.batch-reset-reopen .ta-btn { flex: none; }
.batch-confirm-panel { border-left: 3px solid #136548; }
.batch-confirm-form { display: grid; gap: 14px; margin-top: 14px; }
.batch-confirm-form .ta-field > span { color: #222a29; font-size: 13px; font-weight: 500; }
.batch-confirm-form .ta-input, .batch-confirm-form .ta-textarea { min-height: 40px; font-size: 14px; }
.batch-confirm-form .ta-btn { justify-self: start; }
.batch-confirm-collapsed { padding: 2px 0; }
.batch-confirm-collapsed summary { color: #495a54; font-size: 14px; font-weight: 500; cursor: pointer; }
.batch-confirm-collapsed p { margin: 8px 0 0; }
.batch-results { display: flex; flex-direction: column; gap: 0; }
.batch-results-head { display: flex; align-items: flex-end; justify-content: space-between; gap: 16px; border-bottom: 1px solid #cfd5cf; }
.batch-filter-tabs { display: flex; align-items: center; gap: 24px; }
.batch-filter-tabs button { position: relative; min-height: 44px; padding: 0 1px; border: 0; background: transparent; color: #34413e; font-size: 14.5px; cursor: pointer; }
.batch-filter-tabs button:hover { color: #136548; }
.batch-filter-tabs button.is-active { color: #136548; font-weight: 600; }
.batch-filter-tabs button.is-active::after { content: ""; position: absolute; left: 0; right: 0; bottom: -1px; height: 3px; background: #136548; }
.batch-results-actions { padding-bottom: 6px; }
.batch-page--teacher .batch-table { width: 100%; min-width: 760px; border-collapse: collapse; }
.batch-page--teacher .batch-table th { height: 42px; padding: 0 12px; border-bottom: 1px solid #cfd5cf; background: #f6f6f2; color: #37433f; font-size: 13px; font-weight: 500; }
.batch-page--teacher .batch-table td { height: 54px; padding: 9px 12px; border-bottom: 1px solid #e1e4df; color: #222a29; font-size: 14px; vertical-align: middle; }
.batch-page--teacher .batch-table tr.is-error { background: #fdf5f2; }
.batch-page--teacher .batch-table tr.is-error td { color: #7a3028; }
.batch-row-result { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.batch-row-result p { margin: 0; color: #495a54; font-size: 13px; }
.batch-row-errors { display: grid; gap: 2px; color: #a23e33 !important; font-weight: 500; }
.batch-page--teacher .ta-badge { min-height: 22px; font-size: 12px; }
.batch-page--teacher .ta-badge.is-green { background: #e1ebe3; color: #136548; }
.batch-page--teacher .ta-badge.is-danger { background: #faeae6; color: #a23e33; }
.batch-bottom-actions { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding-top: 6px; }
.batch-bottom-actions .ta-btn { min-height: 37px; }
.reset-confirm-body { display: grid; gap: 14px; }
.reset-scope-list { display: grid; gap: 0; margin: 0; }
.reset-scope-list > div { display: grid; grid-template-columns: 92px minmax(0, 1fr); align-items: baseline; gap: 12px; padding: 10px 0; border-bottom: 1px solid #e1e4df; }
.reset-scope-list > div:first-child { border-top: 1px solid #e1e4df; }
.reset-scope-list dt { color: #66706c; font-size: 13px; }
.reset-scope-list dd { margin: 0; color: #222a29; font-size: 14px; font-weight: 500; overflow-wrap: anywhere; }
.reset-warning { margin: 0; border-left: 3px solid #a23e33; padding: 12px 14px; font-size: 13px; line-height: 1.65; }
.batch-page--teacher .teacher-ack { display: inline-flex; align-items: flex-start; gap: 8px; color: #37433f; font-size: 13px; line-height: 1.5; cursor: pointer; }
.batch-page--teacher .teacher-ack input { flex: none; width: 16px; height: 16px; margin: 2px 0 0; accent-color: #136548; }
.batch-page--teacher .batch-confirm-form .ta-btn { display: inline-flex; align-items: center; justify-content: center; min-height: 37px; padding: 0 18px; border: 1px solid #136548; border-radius: 4px; background: #136548; color: #fff; font-size: 14px; font-weight: 500; cursor: pointer; }
.batch-page--teacher .batch-confirm-form .ta-btn:disabled { opacity: .48; cursor: not-allowed; }
.batch-page--teacher .review-dialog { padding: 24px 26px; border-radius: 6px; }
.batch-page--teacher .review-dialog-actions .ta-btn { min-height: 37px; padding: 0 16px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #222a29; font-size: 14px; cursor: pointer; }
.batch-page--teacher .review-dialog-actions .ta-btn-primary { border-color: #136548; background: #136548; color: #fff; }
@media (max-width: 720px) {
  .batch-reset-reopen, .batch-bottom-actions { align-items: stretch; flex-direction: column; }
  .batch-reset-reopen .ta-btn, .batch-bottom-actions .ta-btn { width: 100%; min-height: 44px; }
  .batch-filter-tabs { gap: 16px; overflow-x: auto; }
  .batch-page--teacher .batch-results-head { align-items: stretch; flex-direction: column; gap: 4px; }
  .batch-page--teacher .batch-results-actions { align-self: flex-end; }
}

/* ── 管理员 AD07/AD08/AD12/AD75/AD78（仅 .bd-* 生效） ────────────────── */
.bd-admin { gap: 20px; }
.bd-head { margin-bottom: 0; }
.bd-sub { gap: 16px; font-size: var(--ws-secondary-size); }
.bd-title-mobile { display: none; }
.bd-error-callout { margin: 0; }
.bd-error-list { margin: 0 0 6px; padding-left: 18px; line-height: 1.75; }
.bd-error-callout p { margin: 0; }
.bd-summary-strip { display: flex; flex-wrap: wrap; align-items: baseline; gap: 10px 28px; padding: 13px 0; border-top: 1px solid var(--ws-border-strong); border-bottom: 1px solid var(--ws-border); font-size: var(--ws-body-size); color: var(--ws-ink); }
.bd-summary-strip .is-danger, .bd-summary-strip .is-danger strong { color: var(--ws-danger); }
.bd-summary-compact { padding: 10px 0; margin-bottom: 14px; font-size: var(--ws-secondary-size); gap: 8px 20px; }
.bd-stepper { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; list-style: none; margin: 0; padding: 14px 0; border-top: 1px solid var(--ws-border); border-bottom: 1px solid var(--ws-border); font-size: var(--ws-body-size); color: var(--ws-muted); }
.bd-stepper li { display: inline-flex; align-items: center; gap: 8px; }
.bd-stepper li.is-done { color: var(--ws-ink); }
.bd-stepper li.is-active { color: var(--ws-primary); font-weight: 600; }
.bd-two-col { display: grid; grid-template-columns: minmax(0, 1fr) 320px; gap: 40px; align-items: start; padding-top: 4px; }
.bd-main { min-width: 0; display: flex; flex-direction: column; gap: 16px; }
.bd-rail { min-width: 0; padding-left: 32px; border-left: 1px solid var(--ws-border); }
.bd-section-title { margin-bottom: 14px; }
.bd-section-head { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; margin-bottom: 12px; }
.bd-readonly-tag { font-size: var(--ws-secondary-size); }
.bd-jump-rows { align-self: flex-start; font-size: var(--ws-secondary-size); }
.bd-neutral-note { margin: 0; border-left-color: var(--ws-muted); background: var(--ws-surface-subtle); color: var(--ws-ink); }
.bd-confirm-form { display: grid; gap: 16px; }
.bd-ack { display: inline-flex; align-items: flex-start; gap: 8px; font-size: var(--ws-secondary-size); color: var(--ws-ink); line-height: 1.5; cursor: pointer; }
.bd-ack input { flex: none; margin-top: 2px; }
.bd-confirm-form .ws-btn { justify-self: start; }
.bd-cred-section { padding: 20px 0; border-top: 1px solid var(--ws-border); border-bottom: 1px solid var(--ws-border); max-width: 640px; }
.bd-rows-section { display: flex; flex-direction: column; gap: 12px; }
.bd-rows-spaced { margin-top: 12px; padding-top: 24px; border-top: 1px solid var(--ws-border); }
.bd-rows-head { display: flex; flex-wrap: wrap; align-items: flex-end; justify-content: space-between; gap: 12px; }
.bd-filter-tabs { border-bottom: 0; }
.bd-rows-actions { display: flex; align-items: center; gap: 8px; }
.bd-col-rownum { width: 92px; }
.bd-admin :deep(.ws-table tr.is-highlight td) { background: var(--ws-selected); }
.bd-err-text { color: var(--ws-danger); font-weight: 500; }
.bd-mobile-list, .bd-mobile-note, .bd-dl-mobile { display: none; }
.bd-kv { margin: 0; border-top: 1px solid var(--ws-border); }
.bd-kv > div { display: flex; align-items: baseline; justify-content: space-between; gap: 16px; padding: 13px 0; border-bottom: 1px solid var(--ws-border); font-size: var(--ws-body-size); }
.bd-kv dt { color: var(--ws-muted); font-size: var(--ws-secondary-size); }
.bd-kv dd { margin: 0; color: var(--ws-ink); text-align: right; overflow-wrap: anywhere; }
.bd-bottom-bar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; padding-top: 10px; }
.bd-review-body { width: auto; max-height: none; padding: 0; border: 0; border-radius: 0; background: transparent; box-shadow: none; display: grid; gap: 10px; }
@media (max-width: 980px) {
  .bd-two-col { grid-template-columns: 1fr; gap: 28px; }
  .bd-rail { padding-left: 0; padding-top: 24px; border-left: 0; border-top: 1px solid var(--ws-border); }
}
@media (max-width: 720px) {
  .bd-admin { padding-bottom: 76px; }
  .bd-title-desktop, .bd-head-actions-desktop, .bd-desktop-table, .bd-refresh-inline, .bd-back-desktop { display: none; }
  .bd-title-mobile { display: inline; }
  .bd-stepper { grid-template-columns: repeat(2, minmax(0, 1fr)); font-size: var(--ws-secondary-size); }
  .bd-mobile-list { display: grid; gap: 18px; list-style: none; margin: 4px 0 0; padding: 0; }
  .bd-mobile-card-title { margin: 0 0 10px; font-size: 16px; font-weight: 600; color: var(--ws-ink); }
  .bd-conflict-jump { margin-top: 10px; font-size: var(--ws-secondary-size); }
  .bd-mobile-note { display: block; margin: 6px 0 0; border-left-color: var(--ws-muted); background: var(--ws-surface-subtle); color: var(--ws-ink); }
  .bd-dl-mobile { display: inline-flex; }
  .bd-bottom-sticky { position: fixed; left: 0; right: 0; bottom: 0; z-index: 40; padding: 10px 16px calc(10px + env(safe-area-inset-bottom, 0px)); border-top: 1px solid var(--ws-border); background: var(--ws-canvas); box-shadow: 0 -6px 20px rgb(20 36 29 / 8%); }
  .bd-bottom-sticky .ws-btn { flex: 1; }
}
</style>
