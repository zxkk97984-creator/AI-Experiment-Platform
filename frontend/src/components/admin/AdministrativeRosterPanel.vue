<script setup>
import { computed, onBeforeUnmount, ref, useId, watch } from 'vue'
import { administrativeAPI, allAdministrativeClasses } from '../../api/administrative.js'
import { usersAPI } from '../../api/users.js'
import { errorMessage } from '../../api/accountManagement.js'
import AppIcon from '../ui/AppIcon.vue'
import WsDialog from '../workspace/WsDialog.vue'
import WsPagination from '../workspace/WsPagination.vue'

const props = defineProps({
  klass: { type: Object, required: true },
  inDrawer: { type: Boolean, default: false },
})
const emit = defineEmits(['close', 'changed'])

const dialogId = useId()
const searchInputRef = ref(null)

const rows = ref([])
const total = ref(0)
const page = ref(1)
const loading = ref(false)
const history = ref(false)
const query = ref('')
const candidates = ref([])
const searched = ref(false)
const selected = ref([])
const targets = ref([])
const error = ref('')
const dialogError = ref('')
const busy = ref(false)
const action = ref(null)
const loadingTargets = ref(false)
const loadFailed = ref(false)

let generation = 0
let searchGeneration = 0
let targetGeneration = 0

const active = computed(() => props.klass.status === 'active')
const canTransfer = computed(() => (
  active.value && selected.value.length > 0 && !loading.value && !loadingTargets.value && !busy.value && !action.value
))
const canApply = computed(() => {
  const a = action.value
  if (!active.value || busy.value || !a?.reason.trim()) return false
  return a.kind !== 'transfer' || targets.value.some(c => c.id === Number(a.target))
})

const dialogTitle = computed(() => {
  if (!action.value) return ''
  if (action.value.kind === 'transfer') return '学籍转班确认（行政班）'
  if (action.value.kind === 'remove') return '移出行政班'
  return '加入行政班'
})

function cancelTransferRequest() {
  targetGeneration++
  loadingTargets.value = false
}

function clearCandidates() {
  searchGeneration++
  candidates.value = []
  searched.value = false
}

async function load() {
  const request = ++generation
  loading.value = true
  loadFailed.value = false
  error.value = ''
  selected.value = []
  rows.value = []
  total.value = 0
  try {
    const { data } = await administrativeAPI.listStudents(props.klass.id, {
      page: page.value,
      page_size: 20,
      history: history.value,
    })
    if (request !== generation) return
    const last = Math.max(1, Math.ceil(data.total / 20))
    if (page.value > last) {
      page.value = last
      return load()
    }
    rows.value = data.items
    total.value = data.total
  } catch (e) {
    if (request === generation) {
      error.value = errorMessage(e)
      loadFailed.value = true
    }
  } finally {
    if (request === generation) loading.value = false
  }
}

async function search() {
  clearCandidates()
  const request = searchGeneration
  error.value = ''
  try {
    const { data } = await usersAPI.listStudents({
      q: query.value.trim() || undefined,
      page: 1,
      page_size: 30,
    })
    if (request === searchGeneration) {
      candidates.value = data.items || []
      searched.value = true
    }
  } catch (e) {
    if (request === searchGeneration) error.value = errorMessage(e)
  }
}

async function openTransferFor(students) {
  if (!active.value || loading.value || loadingTargets.value || busy.value || action.value || !students.length) return
  const request = ++targetGeneration
  loadingTargets.value = true
  error.value = ''
  dialogError.value = ''
  try {
    const choices = await allAdministrativeClasses({ status: 'active' })
    if (request !== targetGeneration) return
    targets.value = choices.filter(c => c.id !== props.klass.id)
    if (!targets.value.length) {
      error.value = '暂无其他可用的目标行政班'
      return
    }
    action.value = { kind: 'transfer', target: '', reason: '', students }
  } catch (e) {
    if (request === targetGeneration) error.value = errorMessage(e)
  } finally {
    if (request === targetGeneration) loadingTargets.value = false
  }
}

function transfer() {
  if (!canTransfer.value) return
  const students = rows.value.filter(row => row.status === 'active' && selected.value.includes(row.id))
  openTransferFor(students)
}

function openRemove(student) {
  dialogError.value = ''
  action.value = { kind: 'remove', student, reason: '' }
}

function openAdd(student) {
  dialogError.value = ''
  action.value = { kind: 'add', student, reason: '' }
}

function closeAction() {
  if (busy.value) return
  action.value = null
  dialogError.value = ''
}

async function apply() {
  if (!canApply.value) return
  busy.value = true
  dialogError.value = ''
  error.value = ''
  try {
    const a = action.value
    const reasonText = a.reason.trim()
    if (a.kind === 'add') {
      await administrativeAPI.addStudents(props.klass.id, { student_ids: [a.student.id], reason: reasonText })
    } else if (a.kind === 'remove') {
      await administrativeAPI.removeStudent(props.klass.id, a.student.id, reasonText)
    } else {
      await administrativeAPI.transferStudents(props.klass.id, {
        student_ids: a.students.map(student => student.id),
        target_class_id: Number(a.target),
        reason: reasonText,
      })
    }
    action.value = null
    clearCandidates()
    await load()
    emit('changed')
  } catch (e) {
    dialogError.value = errorMessage(e)
  } finally {
    busy.value = false
  }
}

function statusText(status) {
  return { active: '在班', removed: '已离班', transferred: '已转班' }[status] || status
}

function focusSearch() {
  searchInputRef.value?.focus?.()
}

defineExpose({ focusSearch })

// A pending destination request belongs to the exact selection and dialog that started it.
watch([selected, action], cancelTransferRequest, { flush: 'sync' })
watch(query, clearCandidates, { flush: 'sync' })
watch(() => props.klass.id, () => {
  page.value = 1
  history.value = false
  action.value = null
  query.value = ''
  clearCandidates()
  load()
}, { immediate: true })

onBeforeUnmount(() => {
  generation++
  searchGeneration++
  targetGeneration++
})
</script>

<template>
  <section class="admin-panel administrative-roster" :class="{ 'is-drawer': inDrawer }">
    <header v-if="!inDrawer" class="admin-section-head">
      <div>
        <button class="ws-link" type="button" @click="emit('close')">
          <AppIcon name="back" :size="14" aria-hidden="true" />
          返回行政班列表
        </button>
        <h2 class="roster-heading">{{ klass.major?.name }} · {{ klass.entry_year }} 级 · {{ klass.name }}</h2>
        <p class="admin-muted">行政归属变更属于学籍调整，不会修改课程教学班名单或历史成绩。</p>
      </div>
      <RouterLink
        v-if="active"
        class="ws-btn"
        :to="{ path: '/admin/accounts', query: { administrative_class_id: klass.id } }"
      >
        导入班内学生
      </RouterLink>
    </header>

    <div v-if="!active" class="ws-alert is-info" role="status">
      该行政班已归档，当前成员名单仅供查看。
    </div>

    <p v-if="error" role="alert" class="account-error">{{ error }}</p>

    <form v-if="active" class="admin-toolbar roster-toolbar" @submit.prevent="search">
      <label class="acad-search roster-search">
        <AppIcon name="search" :size="15" aria-hidden="true" />
        <input
          ref="searchInputRef"
          v-model="query"
          type="text"
          placeholder="查找已有学生（姓名、学号）"
          aria-label="查找已有学生"
        />
      </label>
      <button class="ws-btn ws-btn-sm" type="submit">搜索</button>
      <button class="ws-btn ws-btn-sm" type="button" :disabled="!canTransfer" @click="transfer">
        {{ loadingTargets ? '加载目标班…' : `行政转班（${selected.length}）` }}
      </button>
      <RouterLink
        v-if="inDrawer"
        class="ws-link roster-import-link"
        :to="{ path: '/admin/accounts', query: { administrative_class_id: klass.id } }"
      >
        批量导入
      </RouterLink>
    </form>

    <ul v-if="candidates.length" class="admin-candidates" aria-label="学生搜索候选">
      <li v-for="student in candidates" :key="student.id">
        <div class="acad-cell-primary">
          <strong>{{ student.real_name }}</strong>
          <small>{{ student.student_no || student.username }}</small>
        </div>
        <button type="button" class="ws-link" @click="openAdd(student)">加入此行政班</button>
      </li>
    </ul>
    <p v-else-if="searched && !error" class="admin-muted" role="status">没有匹配的学生，请核对姓名或学号。</p>

    <div class="roster-filter-row">
      <label class="admin-check">
        <input v-model="history" type="checkbox" @change="page = 1; load()" />
        包含历史关系
      </label>
      <span class="admin-muted">共 {{ total }} 条</span>
    </div>

    <div v-if="loading" class="acad-loading" role="status" aria-label="正在加载名单">
      <span v-for="i in 4" :key="i"></span>
    </div>
    <div v-else-if="loadFailed" class="ws-empty">
      <strong>名单加载失败</strong>
      <button type="button" class="ws-btn ws-btn-sm" @click="load">重试加载名单</button>
    </div>
    <div v-else-if="!rows.length" class="ws-empty">
      <strong>暂无行政成员</strong>
      <p>可搜索已有学生加入，或通过批量导入添加班内学生。</p>
    </div>
    <div v-else class="ws-table-wrap">
      <table class="ws-table">
        <thead>
          <tr>
            <th scope="col" class="acad-check-col"><span class="ws-sr-only">选择</span></th>
            <th scope="col">学生</th>
            <th scope="col">状态</th>
            <th scope="col" class="is-actions">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in rows" :key="row.membership_id">
            <td class="acad-check-col">
              <input
                v-if="active && row.status === 'active'"
                v-model="selected"
                type="checkbox"
                :value="row.id"
                :aria-label="`选择 ${row.real_name}`"
              />
            </td>
            <td>
              <div class="acad-cell-primary">
                <strong>{{ row.real_name }}</strong>
                <small>{{ row.student_no || row.username }}</small>
              </div>
            </td>
            <td>
              <span :class="row.status === 'active' ? 'acad-status-active' : 'acad-status-muted'">
                {{ statusText(row.status) }}
              </span>
            </td>
            <td class="is-actions">
              <div v-if="active && row.status === 'active'" class="acad-row-actions">
                <button
                  type="button"
                  class="ws-link"
                  data-action="transfer"
                  :disabled="loadingTargets || busy"
                  @click="openTransferFor([row])"
                >
                  调整归属
                </button>
                <button
                  type="button"
                  class="ws-link is-danger"
                  data-action="remove"
                  :disabled="busy"
                  @click="openRemove(row)"
                >
                  移出行政班
                </button>
              </div>
              <span v-else class="admin-muted">—</span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <WsPagination
      v-if="!loading && !loadFailed && total > 0"
      :page="page"
      :page-size="20"
      :total="total"
      :show-page-size="false"
      aria-label="行政班成员分页"
      @change="page = $event; load()"
    />

    <p class="acad-neutral-note">
      调整行政班归属属于学籍变更，不会自动变更课程教学班名单或历史成绩。如需课程转班，请前往授课安排。
    </p>

    <WsDialog
      :model-value="!!action"
      :title="dialogTitle"
      size="confirm"
      :danger="action?.kind === 'remove'"
      :busy="busy"
      :close-on-backdrop="!busy"
      @update:model-value="val => { if (!val) closeAction() }"
    >
      <form v-if="action" :id="`${dialogId}-form`" class="acad-form" @submit.prevent="apply">
        <div class="ws-alert is-info">
          <template v-if="action.kind === 'transfer'">
            本次为<strong>学籍转班</strong>（非课程转班）：转移已选择的 {{ action.students.length }} 名学生至目标行政班。课程教学班名单、历史提交与成绩保持原归属不变。
          </template>
          <template v-else>
            {{ action.kind === 'add' ? '加入' : '移出' }}：{{ action.student.real_name }}（{{ action.student.student_no || action.student.username }}）。仅调整行政班学籍归属，课程教学班与成绩保持原归属。
          </template>
        </div>

        <ul v-if="action.kind === 'transfer'" class="transfer-students" aria-label="待转班学生">
          <li v-for="student in action.students" :key="student.id">
            <strong>{{ student.real_name }}</strong>
            <span class="ws-mono">{{ student.student_no || student.username }}</span>
          </li>
        </ul>

        <p v-if="dialogError" role="alert" class="account-error">{{ dialogError }}</p>

        <div v-if="action.kind === 'transfer'" class="ws-field">
          <label :for="`${dialogId}-target`">目标行政班<span class="acad-required" aria-hidden="true">*</span></label>
          <DsSelect :id="`${dialogId}-target`" v-model="action.target" required :disabled="busy">
            <option value="">请选择目标行政班</option>
            <option v-for="c in targets" :key="c.id" :value="c.id">
              {{ c.major?.name ? `${c.major.name} · ` : '' }}{{ c.entry_year ? `${c.entry_year}级 · ` : '' }}{{ c.name }}{{ c.code ? `（${c.code}）` : '' }}
            </option>
          </DsSelect>
        </div>

        <div class="ws-field">
          <label :for="`${dialogId}-reason`">操作原因<span class="acad-required" aria-hidden="true">*</span></label>
          <input
            :id="`${dialogId}-reason`"
            v-model="action.reason"
            class="ws-input"
            required
            maxlength="500"
            :disabled="busy"
            placeholder="请说明本次行政归属变更原因"
          />
        </div>
      </form>
      <template #footer>
        <button type="button" class="ws-btn" data-cancel :disabled="busy" @click="closeAction">取消</button>
        <button
          type="submit"
          :form="`${dialogId}-form`"
          class="ws-btn"
          :class="action?.kind === 'remove' ? 'ws-btn-danger' : 'ws-btn-primary'"
          :disabled="!canApply"
        >
          {{ busy ? '保存中…' : '确认变更' }}
        </button>
      </template>
    </WsDialog>
  </section>
</template>

<style scoped>
.roster-heading {
  margin-top: 6px;
}
.roster-toolbar {
  align-items: center;
}
.roster-search {
  flex: 1 1 200px;
  width: auto;
}
.roster-import-link {
  margin-left: auto;
  font-size: 13px;
}
.roster-filter-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.transfer-students {
  margin: 0;
  padding: 0;
  list-style: none;
  max-height: 11rem;
  overflow: auto;
  border-top: 1px solid var(--ws-border, #e1e4df);
}
.transfer-students li {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 4px;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  font-size: 13.5px;
}
</style>
