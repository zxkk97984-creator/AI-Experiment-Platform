<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import TeacherPagination from '../../components/teacher/TeacherPagination.vue'
import CredentialExportPanel from '../../components/admin/CredentialExportPanel.vue'
import { accountAPI, batchKinds, batchStatuses, downloadBlob, errorMessage } from '../../api/accountManagement.js'
import { areaPathForRole } from '../../router/roleHome.js'
import { useAuthStore } from '../../stores/auth.js'
const route = useRoute()
const auth = useAuthStore()
const role = computed(() => auth.role || auth.user?.role || '')
const area = (suffix) => areaPathForRole(role.value, suffix)
const batch = ref(null)
const page = ref(1)
const error = ref('')
const busy = ref(false)
const acknowledged = ref(false)
const password = ref('')
const reason = ref('')
const reviewOpen = ref(false)
let timer
let disposed = false
let generation = 0
const batchErrors = { PREVIEW_CHANGED: '名单或班级发生变化，请重新上传预检', ACTOR_UNAVAILABLE: '操作人的权限已变化，任务已停止', DATABASE_CONFLICT: '数据发生并发冲突，请核对结果后重新预检', RETRY_EXHAUSTED: '后台任务多次重试未成功，请联系管理员检查服务', ACCOUNT_SECRET_INVALID: '账号加密配置不可用，请联系系统维护人员' }
const names = { new_accounts: '新账号', new_classes: '新建行政班', reused_accounts: '复用账号', memberships: '班级关系', filled_departments: '补全院系', enrolled: '已入班', already_enrolled: '已在班', unchanged: '无变化', errors: '错误行', selected: '已选择', eligible: '可重置', skipped: '跳过', succeeded: '成功', create_class: '新教学班' }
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
async function load() {
  clearTimeout(timer)
  const request = ++generation
  try {
    const { data } = await accountAPI.batch(route.params.id, { page: page.value })
    if (request !== generation || disposed) return
    batch.value = data
    if (!busy.value) error.value = ''
    reviewOpen.value = false
  }
  catch (e) { if (request === generation && !disposed) error.value = errorMessage(e) }
  if (request === generation && !disposed && ['queued', 'preparing', 'applying'].includes(batch.value?.status)) timer = setTimeout(load, 3000)
}
onMounted(load)
onUnmounted(() => { disposed = true; clearTimeout(timer) })
async function confirm() {
  if (busy.value || !acknowledged.value || batch.value?.summary.errors || batch.value?.status !== 'preview' || !reviewReady.value) return
  if (needsSecondConfirm.value) { reviewOpen.value = true; return }
  await submitConfirm()
}
async function submitConfirm() {
  reviewOpen.value = false
  busy.value = true; error.value = ''
  try {
    await accountAPI.confirm(batch.value.id, { preview_digest: batch.value.preview_digest, current_password: password.value || null, reason: reason.value || null })
    password.value = ''; await load()
  } catch (e) { error.value = errorMessage(e); await load() }
  finally { busy.value = false }
}
async function report() {
  try { downloadBlob((await accountAPI.report(batch.value.id)).data, '名单处理结果.xlsx') }
  catch (e) { error.value = errorMessage(e) }
}
function explanation(row) {
  if (row.result.errors?.length) return row.result.errors.join('；')
  if (row.result.message) return row.result.message
  if (row.result.duplicate) return '重复行，不重复创建'
  return ({ create_class: '创建班级', create_user: '创建学生账号', reuse_user: '复用现有账号', unchanged: '无变化' })[row.result.action] || row.status
}
</script>
<template>
  <AppLayout content-mode="list"><div class="account-page">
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
          <button class="btn-primary" :disabled="busy || !acknowledged || !!batch.summary.errors || !reviewReady">{{ busy ? '正在确认…' : '确认并后台执行' }}</button>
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
  </div></AppLayout>
</template>
<style scoped>
.review-dialog-backdrop { position: fixed; inset: 0; z-index: 1100; display: grid; place-items: center; padding: var(--space-4); background: color-mix(in oklch, var(--fg) 35%, transparent); }
.review-dialog { width: min(100%, 520px); max-height: 90vh; overflow: auto; padding: var(--space-6); border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--surface); box-shadow: var(--shadow-lg); }
.review-dialog h2 { margin: 0 0 var(--space-3); font-size: var(--text-xl); }
.review-dialog p { margin: 0 0 var(--space-3); line-height: 1.65; }
.review-dialog p strong { font-family: var(--font-mono); color: var(--fg); }
.review-dialog-actions { display: flex; justify-content: flex-end; gap: var(--space-2); margin-top: var(--space-4); }
</style>
