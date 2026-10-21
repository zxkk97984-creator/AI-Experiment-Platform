<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import TeacherPagination from '../../components/teacher/TeacherPagination.vue'
import { administrativeAPI } from '../../api/administrative.js'
import { accountAPI, batchKinds, batchStatuses, downloadBlob, errorMessage } from '../../api/accountManagement.js'
const route = useRoute()
const router = useRouter()
const kind = ref(route.query.administrative_class_id ? 'administrative_class_students' : 'administrative_students')
const classId = ref(route.query.administrative_class_id || '')
const classes = ref([])
const file = ref(null)
const batches = ref([])
const page = ref(1)
const total = ref(0)
const busy = ref(false)
const error = ref('')
const resetScope = ref('class')
const resetQuery = ref('')
const resetMode = ref('file')
const resetFile = ref(null)
const resetClassId = ref(route.query.administrative_class_id || '')
const resetReady = computed(() => resetScope.value === 'class' ? !!resetClassId.value : resetMode.value === 'file' ? !!resetFile.value : true)
async function allPages(fetcher) {
  const rows = []; let current = 1
  while (true) { const { data } = await fetcher({ page: current++, page_size: 100 }); rows.push(...data.items); if (rows.length >= data.total || !data.items.length) return rows }
}
async function loadBatches() {
  try { const { data } = await accountAPI.batches({ page: page.value }); batches.value = data.items; total.value = data.total }
  catch (e) { error.value = errorMessage(e) }
}
onMounted(async () => {
  try { classes.value = await allPages(administrativeAPI.listClasses); await loadBatches() }
  catch (e) { error.value = errorMessage(e) }
})
async function template() {
  try { downloadBlob((await accountAPI.template(kind.value)).data, `${kind.value}.xlsx`) }
  catch (e) { error.value = errorMessage(e) }
}
async function preview() {
  if (!file.value) { error.value = '请选择名单文件'; return }
  busy.value = true; error.value = ''
  try {
    const data = new FormData(); data.append('kind', kind.value); data.append('file', file.value)
    if (kind.value === 'administrative_class_students' && classId.value) data.append('administrative_class_id', classId.value)
    const result = await accountAPI.preview(data)
    await router.push(`/admin/batches/${result.data.id}`)
  } catch (e) { error.value = e.response?.status === 413 ? '名单文件最大 5 MiB，请检查文件大小或代理限制' : errorMessage(e) }
  finally { busy.value = false }
}
async function resetTemplate() {
  try { downloadBlob((await accountAPI.resetTemplate()).data, '学生密码重置名单.xlsx') }
  catch (e) { error.value = errorMessage(e) }
}
async function previewReset() {
  if (!resetReady.value) { error.value = resetScope.value === 'class' ? '请选择行政班' : '请选择重置名单文件'; return }
  busy.value = true; error.value = ''
  try {
    let result
    if (resetScope.value === 'filter' && resetMode.value === 'file') {
      const form = new FormData(); form.append('file', resetFile.value)
      result = await accountAPI.previewResetFile(form)
    } else {
      const selection = resetScope.value === 'class' ? { administrative_class_id: Number(resetClassId.value) } : { all_matching: true, q: resetQuery.value.trim() || null }
      result = await accountAPI.previewReset(selection)
    }
    const { data } = result
    await router.push(`/admin/batches/${data.id}`)
  } catch (e) { error.value = e.response?.status === 413 ? '重置名单最大 5 MiB，请检查文件大小或代理限制' : errorMessage(e) }
  finally { busy.value = false }
}
</script>
<template>
  <AppLayout content-mode="list"><div class="account-page">
    <header><h1>名单与批次</h1><p class="account-muted">先预检，再确认。导入只追加名单，不移除未出现在文件中的学生。</p></header>
    <p v-if="route.query.class_id" class="account-notice">旧班级链接不能直接作为行政班使用，请重新选择目标行政班。</p>
    <p v-if="error" role="alert" class="account-error">{{ error }}</p>
    <div class="account-grid account-grid--operations">
      <section class="account-panel account-panel--operation">
        <header class="operation-heading"><h2>Excel 名单导入</h2><p class="account-muted">批量创建学生账号或追加行政名单。已有账号的密码不会被覆盖。</p></header>
        <form class="account-form" @submit.prevent="preview">
          <label>导入类型<DsSelect v-model="kind"><option value="administrative_students">学生账号及行政归属</option><option value="administrative_class_students">某行政班学生名单</option><option value="administrative_classes">行政班档案</option></DsSelect></label>
          <label v-if="kind === 'administrative_class_students'">目标行政班<DsSelect v-model="classId" required><option value="">请选择</option><option v-for="c in classes.filter(c => c.status === 'active')" :key="c.id" :value="c.id">{{ c.major?.name }} · {{ c.entry_year }}级 · {{ c.name }}（{{ c.code }}）</option></DsSelect></label>
          <p class="account-muted">行政班跨学期延续，不关联课程。专业和行政班须先建档；学生已有其他行政归属时请办理转班。</p>
          <button type="button" class="btn-ghost" @click="template">下载 Excel 模板</button>
          <label>名单文件<input type="file" accept=".xlsx" required @change="file = $event.target.files[0]" /></label>
          <small class="account-muted">单表，最多 5000 行 / 5 MiB。学号、专业和行政班编码请使用文本格式。</small>
          <button class="btn-primary operation-submit" :disabled="busy">{{ busy ? '正在预检…' : '上传并预检' }}</button>
        </form>
      </section>
      <section class="account-panel account-panel--operation">
        <header class="operation-heading"><h2>批量重置学生密码</h2><p class="account-muted">每人生成独立随机临时密码。禁用或正在考试的学生会跳过；执行后旧登录失效，请下载凭据发放。</p></header>
        <form class="account-form" @submit.prevent="previewReset">
          <label>选择范围<DsSelect v-model="resetScope" :disabled="busy"><option value="class">整个行政班</option><option value="filter">全部匹配学生</option></DsSelect></label>
          <label v-if="resetScope === 'class'">行政班<DsSelect v-model="resetClassId" required :disabled="busy"><option value="">请选择</option><option v-for="c in classes" :key="c.id" :value="c.id">{{ c.major?.name }} · {{ c.entry_year }}级 · {{ c.name }}（{{ c.code }}）</option></DsSelect></label>
          <template v-else>
            <fieldset class="reset-method"><legend>匹配方式</legend><div class="reset-method-options">
              <label><input v-model="resetMode" type="radio" value="file" :disabled="busy" /> Excel 名单匹配</label>
              <label><input v-model="resetMode" type="radio" value="query" :disabled="busy" /> 条件筛选</label>
            </div></fieldset>
            <template v-if="resetMode === 'file'">
              <button type="button" class="btn-ghost reset-template" :disabled="busy" @click="resetTemplate">下载重置名单模板</button>
              <label>重置名单文件<input type="file" accept=".xlsx" required :disabled="busy" @change="resetFile = $event.target.files[0] || null" /></label>
              <small class="account-muted">按学号匹配现有学生；姓名可选，填写后会核对。单表，最多 5000 行 / 5 MiB，学号须为文本格式。</small>
            </template>
            <template v-else>
              <label>精确匹配姓名、账号或学号<input v-model="resetQuery" :disabled="busy" placeholder="输入完整姓名、账号或学号" /></label>
              <p class="account-notice reset-scope-note">留空将选择全部学生，请在下一步仔细核对人数。</p>
            </template>
          </template>
          <button class="btn-primary operation-submit" :disabled="busy || !resetReady">{{ busy ? '正在预览…' : '预览重置名单' }}</button>
        </form>
      </section>
    </div>
    <section class="account-panel"><div class="account-actions"><h2>操作批次</h2><button class="btn-ghost" @click="loadBatches">刷新</button></div>
      <p v-if="!batches.length" class="account-muted">还没有批次。上传文件预检后，会在这里留下记录。</p>
      <table v-else class="account-data"><thead><tr><th>操作</th><th>状态</th><th>创建时间</th><th>详情</th></tr></thead><tbody><tr v-for="b in batches" :key="b.id"><td>{{ batchKinds[b.kind] }}</td><td>{{ batchStatuses[b.status] }}</td><td>{{ new Date(b.created_at).toLocaleString() }}</td><td><RouterLink :to="`/admin/batches/${b.id}`">查看批次</RouterLink></td></tr></tbody></table>
      <TeacherPagination :current-page="page" :page-count="Math.max(1, Math.ceil(total / 20))" :total="total" :page-size="20" @change="page = $event; loadBatches()" />
    </section>
  </div></AppLayout>
</template>
