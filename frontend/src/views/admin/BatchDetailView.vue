<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import TeacherPagination from '../../components/teacher/TeacherPagination.vue'
import TeacherDialog from '../../components/teacher/ui/TeacherDialog.vue'
import CredentialExportPanel from '../../components/admin/CredentialExportPanel.vue'
import { accountAPI, batchKinds, batchStatuses, downloadBlob, errorMessage } from '../../api/accountManagement.js'
import { areaPathForRole } from '../../router/roleHome.js'
import { useAuthStore } from '../../stores/auth.js'
const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const role = computed(() => auth.role || auth.user?.role || '')
const isTeacher = computed(() => role.value === 'teacher')
const area = (suffix) => areaPathForRole(role.value, suffix)
const batch = ref(null)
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
let autoOpenedFor = null
let timer
let disposed = false
let generation = 0
const batchErrors = { PREVIEW_CHANGED: '名单或班级发生变化，请重新上传预检', ACTOR_UNAVAILABLE: '操作人的权限已变化，任务已停止', DATABASE_CONFLICT: '数据发生并发冲突，请核对结果后重新预检', RETRY_EXHAUSTED: '后台任务多次重试未成功，请联系管理员检查服务', ACCOUNT_SECRET_INVALID: '账号加密配置不可用，请联系系统维护人员' }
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
const isPreviewOwner = computed(() => Boolean(batch.value && batch.value.actor_id === auth.user?.id))
const showTeacherResetDialog = computed(() => isTeacher.value && batch.value?.kind === 'password_reset' && isPreview.value && isPreviewOwner.value && !hasErrors.value)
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
onMounted(load)
onUnmounted(() => { disposed = true; clearTimeout(timer) })
async function confirm() {
  if (busy.value || !acknowledged.value || hasErrors.value || batch.value?.status !== 'preview' || !reviewReady.value) return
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
    await load()
  } catch (e) {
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
    if (event.target) event.target.value = ''
    await router.push(area(`/batches/${result.data.id}`))
  } catch (e) {
    error.value = e.response?.status === 413 ? '名单文件最大 5 MiB，请检查文件大小或代理限制' : errorMessage(e)
  } finally { busy.value = false }
}
function explanation(row) {
  if (!isTeacher.value && row.result?.errors?.length) return row.result.errors.join('；')
  const details = rowErrorTexts(row)
  if (details.length) return details.join('；')
  if (row.result?.message) return row.result.message
  if (row.result?.duplicate) return '重复行，不重复创建'
  return ({ create_class: '创建班级', create_user: '创建学生账号', reuse_user: '复用现有账号', unchanged: '无变化' })[row.result?.action] || row.status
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
          <section v-if="hasErrors" class="ta-alert is-danger batch-error-banner" role="alert">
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
              <span v-if="!['errors', 'selected'].includes(key) && !(batch.progress && ['succeeded', 'skipped'].includes(key) && batch.kind === 'password_reset')">{{ names[key] }}：<strong>{{ value }}</strong></span>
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

          <!-- H08：零错才允许确认；有错误时确认区折叠且不渲染密码输入 -->
          <section v-if="isPreview && isPreviewOwner && batch.kind !== 'password_reset'" class="ta-panel batch-confirm-panel">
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
                <button type="submit" class="ta-btn ta-btn-primary" :disabled="busy || !acknowledged || hasErrors || !reviewReady">{{ busy ? '正在确认…' : '确认并后台执行' }}</button>
              </form>
            </template>
            <details v-else class="batch-confirm-collapsed">
              <summary>确认执行本批次（存在错误行，暂不可执行）</summary>
              <p class="ta-help">请先按上方错误修正并重新上传预检；确认区已折叠，不提供密码输入与执行按钮。</p>
            </details>
          </section>
          <section v-else-if="isPreview && isPreviewOwner && batch.kind === 'password_reset' && hasErrors" class="ta-panel batch-confirm-panel">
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
            <button type="submit" form="teacher-reset-confirm-form" class="ta-btn ta-btn-primary" :disabled="busy || !acknowledged || !reviewReady">{{ busy ? '正在确认…' : '确认执行' }}</button>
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

      <!-- 管理员旧 UI 保持不变 -->
      <template v-else>
        <RouterLink :to="area('/accounts')">← 返回名单与批次</RouterLink>
        <p v-if="error" role="alert" class="account-error">{{ error }}</p>
        <template v-if="batch">
          <header><h1>{{ batchKinds[batch.kind] }}</h1><p role="status">{{ batchStatuses[batch.status] }} <span v-if="batch.status === 'preparing'"> · 已准备 {{ batch.prepared }} 份凭据，尚未代表账号已创建</span></p></header>
          <p v-if="batch.offering" class="account-muted">目标教学班：{{ batch.offering.name }}<span v-if="batch.offering.code">（{{ batch.offering.code }}）</span><span v-if="batch.offering.read_only"> · 只读</span></p>
          <div class="account-tags"><span v-for="[key, value] in summary" :key="key">{{ key === 'selected' && batch.scope?.selection === 'excel' ? '名单行' : names[key] }}：{{ value }}</span></div>
          <p v-if="batch.progress?.pending" class="account-muted" role="status">
            {{ ['failed', 'partially_succeeded'].includes(batch.status) ? '未执行' : '待执行' }}：{{ batch.progress.pending }}
          </p>
          <p v-if="batch.error_code" class="account-error">{{ batchErrors[batch.error_code] || '任务未完成，请核对结果并联系系统维护人员' }}。</p>
          <CredentialExportPanel v-if="['succeeded', 'partially_succeeded'].includes(batch.status) && batch.kind !== 'classes'" :batch-id="batch.id" :deliveries="batch.credentials || []" />
          <section v-if="batch.status === 'preview' && batch.actor_id === auth.user?.id" class="account-panel">
            <h2>确认操作范围</h2>
            <p class="account-notice">{{ batch.kind === 'password_reset' ? '执行后会撤销目标学生的旧登录，学生需使用临时密码重新设置个人密码。' : '有错误行时整批不执行。已有学生密码不变，名单只追加；需自动建班的行会在执行时创建行政班。' }}</p>
            <form class="account-form" @submit.prevent="confirm">
              <template v-if="needsReview"><label>{{ reasonLabel }}<textarea v-model="reason" maxlength="500" required /></label><label>{{ passwordLabel }}<input v-model="password" type="password" autocomplete="current-password" required /></label></template>
              <label><span><input v-model="acknowledged" type="checkbox" required /> 我已核对本批次 {{ batch.total }} 行及上述影响</span></label>
              <button class="btn-primary" :disabled="busy || !acknowledged || hasErrors || !reviewReady">{{ busy ? '正在确认…' : '确认并后台执行' }}</button>
            </form>
          </section>
          <section class="account-panel"><div class="account-actions"><h2>逐行结果</h2><button class="btn-ghost" @click="report">下载结果</button><button class="btn-ghost" @click="load">刷新状态</button></div>
            <table class="account-data"><thead><tr><th>行号</th><th>学号 / 班级</th><th>姓名 / 名称</th><th>结果</th></tr></thead><tbody><tr v-for="row in batch.items" :key="row.row_number"><td>{{ row.row_number }}</td><td>{{ row.data.student_no || row.data.class_code }}</td><td>{{ row.data.real_name || row.data.class_name }}</td><td>{{ explanation(row) }}</td></tr></tbody></table>
            <TeacherPagination :current-page="page" :page-count="Math.max(1, Math.ceil(batch.total / 20))" :total="batch.total" :page-size="20" @change="page = $event; load()" />
          </section>
        </template><p v-else role="status">正在加载批次…</p>
        <div v-if="reviewOpen" class="review-dialog-backdrop" @click.self="reviewOpen = false">
          <section role="dialog" aria-modal="true" aria-labelledby="review-dialog-title" class="review-dialog">
            <h2 id="review-dialog-title">确认执行本批次</h2>
            <p>本次将创建 <strong>{{ newClassCount }}</strong> 个行政班、新建 <strong>{{ newAccountCount }}</strong> 个学生账号、复用 <strong>{{ reusedAccountCount }}</strong> 个已有账号。</p>
            <p class="account-muted">执行后按预检结果写入账号、行政归属与名单；已有账号的密码不会被覆盖。请再次核对无误后执行。</p>
            <div class="review-dialog-actions">
              <button type="button" class="btn-ghost" @click="reviewOpen = false">返回核对</button>
              <button type="button" class="btn-primary" :disabled="busy" @click="submitConfirm">确认执行</button>
            </div>
          </section>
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
</style>
