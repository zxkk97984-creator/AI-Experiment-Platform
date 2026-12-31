<script setup>
// 管理员练习题编辑页：录入题目、判题用例与参考解法，配置 AI 评分标准（复用批次 2 组件），发布 / 归档。
// 六态：加载 / 空数据（新建未保存或题目不存在）/ 失败 / 排队（AI 生成或判题队列）/ 额度耗尽 / 权限不足。
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { onBeforeRouteLeave, RouterLink, useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import DashboardAsyncState from '../../components/dashboard/DashboardAsyncState.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import AISetupPanel from '../../components/ai/AISetupPanel.vue'
import WsDialog from '../../components/workspace/WsDialog.vue'
import WsSelect from '../../components/workspace/WsSelect.vue'
import { editableCases } from '../../components/practice/practiceCaseEditor.js'
import PracticeNotice from '../../components/practice/PracticeNotice.vue'
import {
  isPermissionError,
  isQuotaError,
  missingRequirementsText,
  practiceErrorMessage,
  problemStatusMeta,
} from '../../components/practice/practiceHelpers.js'
import { adminPracticeAPI } from '../../api/practice.js'
import { isNavigationApproved, registerDraftSource, requestNavigation } from '../../composables/useLeaveGuard.js'
import { useAppStore } from '../../stores/app.js'

const route = useRoute()
const router = useRouter()
const app = useAppStore()

const isNew = computed(() => route.params.id === 'new' || route.params.id === undefined)
const problemId = computed(() => (isNew.value ? null : Number(route.params.id)))

const TABS = [
  { key: 'content', label: '题目内容' },
  { key: 'cases', label: '测试用例' },
  { key: 'ai', label: 'AI 评分标准' },
]

const DIFFICULTY_CHOICES = [
  { value: 'easy', label: '简单' },
  { value: 'medium', label: '中等' },
  { value: 'hard', label: '困难' },
]

const activeTab = ref('content')
const loading = ref(!isNew.value)
const error = ref('')
const forbidden = ref(false)
const notFound = ref(false)
const saving = ref(false)
const actionBusy = ref(false)
const pendingAction = ref('')
const preflight = ref(null)
const problem = ref(null)
const jsonErrors = ref({})
let skipNextRouteGuard = false

const PYTHON_IDENT_RE = /^[A-Za-z_][A-Za-z0-9_]*$/

function defaultForm() {
  return {
    title: '',
    difficulty: 'easy',
    tags: '',
    function_name: 'solution',
    prompt: '',
    starter_code: '',
    public_cases: '[]',
    hidden_tests: '[]',
    time_limit_ms: 2000,
    memory_limit_kb: 262144,
    reference_solution: '',
    teacher_constraints: '',
  }
}

const form = ref(defaultForm())
const savedForm = ref({ ...form.value })
const caseLocks = ref({})
const busy = computed(() => saving.value || actionBusy.value)
const dirty = computed(() => Object.keys(form.value).some((key) => form.value[key] !== savedForm.value[key]))
const isArchived = computed(() => problem.value?.status === 'archived')
const hasId = computed(() => Boolean(problemId.value))
const status = computed(() => problemStatusMeta(problem.value?.status || 'draft'))
// 预检接口只统计已发布题目。草稿不在待补齐列表中，不代表已就绪。
const canShowPreflight = computed(() => problem.value?.status === 'published' && Array.isArray(preflight.value?.problems))
const aiReady = computed(() => !preflight.value?.problems?.some((item) => item.id === problemId.value))
const aiMissing = computed(() => {
  const entry = (preflight.value?.problems || []).find((item) => item.id === problemId.value)
  return entry?.missing || []
})
const queue = computed(() => preflight.value?.queue || {})
const aiBudget = computed(() => preflight.value?.ai_budget || {})
const quotaExhausted = computed(() => aiBudget.value.exhausted === true)

function applyProblem(data) {
  problem.value = data
  const publicCases = editableCases(data.public_cases || [])
  const hiddenTests = editableCases(data.hidden_tests || [])
  caseLocks.value = { public_cases: publicCases.readOnly, hidden_tests: hiddenTests.readOnly }
  form.value = {
    title: data.title || '',
    difficulty: data.difficulty || 'easy',
    tags: (data.tags || []).join(', '),
    function_name: data.function_name || 'solution',
    prompt: data.prompt || '',
    starter_code: data.starter_code || '',
    public_cases: publicCases.text,
    hidden_tests: hiddenTests.text,
    time_limit_ms: data.time_limit_ms ?? 2000,
    memory_limit_kb: data.memory_limit_kb ?? 262144,
    reference_solution: data.reference_solution || '',
    teacher_constraints: data.teacher_constraints ? JSON.stringify(data.teacher_constraints, null, 2) : '',
  }
  savedForm.value = { ...form.value }
}

async function loadPreflight() {
  preflight.value = null
  try {
    const res = await adminPracticeAPI.getAiPreflight()
    preflight.value = res.data
    if (res.data?.ai_budget?.exhausted === true) app.showToast('今日额度已用完', 'warning')
  } catch (e) {
    if (isPermissionError(e)) forbidden.value = true
    if (!forbidden.value) app.showToast(practiceErrorMessage(e, 'AI 预检状态加载失败'), 'warning')
  }
}

async function load() {
  if (isNew.value) {
    savedForm.value = { ...form.value }
    loading.value = false
    await loadPreflight()
    return
  }
  loading.value = true
  error.value = ''
  forbidden.value = false
  notFound.value = false
  try {
    const detail = await adminPracticeAPI.getProblem(problemId.value)
    applyProblem(detail.data)
    await loadPreflight()
  } catch (e) {
    if (isPermissionError(e)) forbidden.value = true
    else if (e.response?.status === 404) notFound.value = true
    else error.value = practiceErrorMessage(e, '题目加载失败，请稍后重试')
    if (error.value) app.showToast(error.value, 'error')
  } finally {
    loading.value = false
  }
}

function parseJsonField(key, label) {
  const raw = String(form.value[key] || '').trim()
  if (!raw) return undefined
  try {
    return JSON.parse(raw)
  } catch {
    jsonErrors.value = { ...jsonErrors.value, [key]: `${label}不是合法的 JSON` }
    return null
  }
}

function buildPayload() {
  jsonErrors.value = {}
  const fnName = String(form.value.function_name ?? '').trim() || 'solution'
  if (!PYTHON_IDENT_RE.test(fnName)) {
    jsonErrors.value.function_name = '入口函数名必须是合法的 Python 标识符（如 solution）'
  }
  const payload = {
    ...form.value,
    title: form.value.title.trim(),
    function_name: fnName,
    tags: form.value.tags.split(',').map((tag) => tag.trim()).filter(Boolean),
  }
  // 更新时只写用户编辑过的字段；标题变更不应重编码用例或覆盖其他页面的配置。
  if (hasId.value) {
    for (const key of Object.keys(payload)) {
      if (form.value[key] === savedForm.value[key]) delete payload[key]
    }
  }
  for (const [key, label] of [['public_cases', '公开用例'], ['hidden_tests', '隐藏测试']]) {
    if (!(key in payload)) continue
    const items = form.value[key].trim() ? parseJsonField(key, label) : []
    if (!Array.isArray(items)) {
      jsonErrors.value[key] ||= `${label}必须是 JSON 数组`
    }
    payload[key] = items
  }
  if ('teacher_constraints' in payload) {
    const constraints = parseJsonField('teacher_constraints', '评分侧重')
    if (constraints !== undefined && (!constraints || typeof constraints !== 'object' || Array.isArray(constraints))) {
      jsonErrors.value.teacher_constraints ||= '评分侧重必须是 JSON 对象'
    }
    payload.teacher_constraints = constraints ?? {}
  }
  if (Object.keys(jsonErrors.value).length) return null
  if (!form.value.title.trim()) {
    app.showToast('请填写题目名称', 'error')
    return null
  }
  return payload
}

async function persist(payload) {
  if (!Object.keys(payload).length) return problem.value
  const res = hasId.value
    ? await adminPracticeAPI.updateProblem(problemId.value, payload)
    : await adminPracticeAPI.createProblem(payload)
  applyProblem(res.data)
  return res.data
}

async function save({ throwOnError = false } = {}) {
  if (busy.value) return false
  const payload = buildPayload()
  if (!payload) {
    if (throwOnError) throw new Error('请先修正表单中的必填项或 JSON 格式错误')
    return false
  }
  saving.value = true
  try {
    const saved = await persist(payload)
    app.showToast('已保存', 'success')
    if (!hasId.value) {
      skipNextRouteGuard = true
      await router.replace(`/admin/practice/problems/${saved.id}/edit`)
    } else {
      await loadPreflight()
    }
    return true
  } catch (e) {
    const msg = isQuotaError(e) ? '今日额度已用完' : practiceErrorMessage(e, '保存失败，请稍后重试')
    app.showToast(msg, 'error')
    if (throwOnError) throw new Error(msg, { cause: e })
    return false
  } finally {
    saving.value = false
  }
}

function publish() {
  if (isArchived.value) return
  if (!busy.value && buildPayload()) pendingAction.value = 'publish'
}

function archive() {
  if (busy.value) return
  if (dirty.value) {
    app.showToast('请先保存修改，再归档题目', 'warning')
    return
  }
  pendingAction.value = 'archive'
}

async function confirmAction() {
  const action = pendingAction.value
  if (!action || busy.value) return
  if (action === 'publish' && isArchived.value) return
  actionBusy.value = true
  let createdId
  try {
    let result
    if (action === 'publish') {
      const payload = buildPayload()
      if (!payload) return
      const saved = await persist(payload)
      if (!hasId.value) createdId = saved.id
      result = await adminPracticeAPI.publishProblem(saved.id)
    } else {
      result = await adminPracticeAPI.archiveProblem(problemId.value)
    }
    applyProblem(result.data)
    if (!createdId && action === 'publish') await loadPreflight()
    app.showToast(action === 'publish' ? '已发布，学生现在可以看到该题' : '已归档，历史提交与成绩保留', 'success')
  } catch (e) {
    app.showToast(practiceErrorMessage(e, '操作失败，请稍后重试'), 'error')
  } finally {
    pendingAction.value = ''
    try {
      if (createdId) {
        skipNextRouteGuard = true
        await router.replace(`/admin/practice/problems/${createdId}/edit`)
      }
    } finally {
      actionBusy.value = false
    }
  }
}

function switchTab(nextKey) {
  if (activeTab.value === nextKey) return
  if (dirty.value && !isArchived.value) {
    const label = TABS.find((t) => t.key === nextKey)?.label || '其他页签'
    requestNavigation(() => { activeTab.value = nextKey }, { actionLabel: `切换到「${label}」` })
    return
  }
  activeTab.value = nextKey
}

function goBack() {
  requestNavigation(() => {
    skipNextRouteGuard = true
    router.push('/admin/practice/problems')
  }, { actionLabel: '返回练习题库' })
}

async function copyText(text, label) {
  try {
    if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(String(text || ''))
      app.showToast(`已复制${label}`, 'success')
    }
  } catch {
    app.showToast('复制失败', 'error')
  }
}

const unregisterDraft = registerDraftSource('practice-problem-edit', {
  get label() {
    return form.value.title.trim() ? `练习题「${form.value.title.trim()}」` : '练习题草稿'
  },
  handlesRouteGuard: true,
  isDirty: () => !forbidden.value && !notFound.value && !isArchived.value && dirty.value,
  save: () => save({ throwOnError: true }),
})

onBeforeRouteLeave((to) => {
  if (skipNextRouteGuard || isNavigationApproved()) {
    skipNextRouteGuard = false
    return true
  }
  if (!dirty.value || isArchived.value) return true
  requestNavigation(() => {
    skipNextRouteGuard = true
    router.push(to.fullPath)
  }, { actionLabel: '离开当前页面' })
  return false
})

onMounted(load)
onBeforeUnmount(() => {
  unregisterDraft()
})
</script>

<template>
  <AppLayout content-mode="form" :mobile-title="isNew ? '新建练习题' : '编辑练习题'">
    <section class="ws-page problem-edit">
      <PracticeNotice v-if="forbidden" tone="danger" title="权限不足" assertive>
        练习题库仅管理员可维护；教师账号只能查看只读排行榜。
      </PracticeNotice>

      <template v-else>
        <PracticeNotice v-if="quotaExhausted" tone="danger" title="今日额度已用完" assertive>
          AI 生成任务需要等预算恢复后才能提交；题目内容仍可编辑与发布。
        </PracticeNotice>
        <PracticeNotice v-if="queue.available === false" tone="warning" title="练习判题队列状态暂不可用">
          请稍后刷新查看排队情况。
        </PracticeNotice>
        <PracticeNotice
          v-else-if="Number(queue.queued) > 0"
          tone="warning"
          :title="`练习判题队列积压 ${queue.queued} 项`"
        >
          练习队列与正式作业、考试队列隔离，超额提交会明确排队。
        </PracticeNotice>

        <DashboardAsyncState
          :loading="loading"
          :error="Boolean(error) && !forbidden && !notFound"
          :empty="notFound"
          empty-title="题目不存在"
          empty-body="该题可能已被删除，返回题库查看其它题目。"
          @retry="load"
        >
          <header class="ws-page-head edit-head">
            <div>
              <h1 class="ws-page-title">{{ isNew ? '新建练习题' : (form.title || '编辑练习题') }}</h1>
              <p class="ws-page-sub head-meta">
                <button type="button" class="ws-link" @click="goBack">
                  <AppIcon name="back" :size="14" aria-hidden="true" />练习题库
                </button>
                <span v-if="hasId" class="ws-mono">题目 #{{ problemId }}</span>
                <span v-if="hasId" aria-hidden="true">/</span>
                <span class="status-text" :class="`is-${problem?.status || 'draft'}`">
                  {{ isNew ? '尚未保存' : status.label }}
                </span>
                <span v-if="dirty && hasId" class="ws-badge is-warning">有未保存修改</span>
                <span
                  v-if="canShowPreflight"
                  class="ws-badge"
                  :class="aiReady ? 'is-primary' : 'is-warning'"
                >
                  {{ aiReady ? 'AI 评分标准已就绪' : 'AI 评分标准未就绪' }}
                </span>
              </p>
            </div>
            <div class="ws-page-actions">
              <button
                type="button"
                class="ws-btn"
                :disabled="busy || isArchived"
                @click="save()"
              >
                {{ saving ? '保存中…' : '保存' }}
              </button>
              <button
                type="button"
                class="ws-btn ws-btn-primary"
                :disabled="busy || isArchived"
                @click="publish"
              >
                {{ problem?.status === 'published' ? '重新发布' : '发布' }}
              </button>
              <button
                v-if="problem?.status === 'published'"
                type="button"
                class="ws-btn ws-btn-danger"
                :disabled="busy"
                @click="archive"
              >
                归档
              </button>
            </div>
          </header>

          <nav class="ws-tabs" role="tablist" aria-label="练习题编辑分区">
            <button
              v-for="tab in TABS"
              :key="tab.key"
              type="button"
              role="tab"
              class="ws-tab"
              :class="{ 'is-active': activeTab === tab.key }"
              :aria-selected="activeTab === tab.key ? 'true' : 'false'"
              @click="switchTab(tab.key)"
            >
              {{ tab.label }}
            </button>
          </nav>

          <PracticeNotice v-if="isNew" tone="info" title="尚未保存的草稿">
            请先保存草稿，再配置 AI 评分标准；使用普通判题发布前，请先填写隐藏测试。
          </PracticeNotice>

          <PracticeNotice
            v-if="canShowPreflight && !aiReady"
            tone="warning"
            title="AI 评分标准未就绪"
            assertive
          >
            {{ missingRequirementsText(aiMissing) || '缺少评分标准或评分版本' }}。切换到 AI 综合判题前必须补齐，否则全局切换会被拒绝。
          </PracticeNotice>

          <div class="edit-split">
            <div class="edit-main">
              <fieldset class="edit-fieldset" :disabled="busy || isArchived">
                <!-- Tab 1: 题目内容 -->
                <section v-show="activeTab === 'content'" class="tab-section" aria-label="题目内容">
                  <h2 class="ws-section-title">基础信息</h2>
                  <label class="ws-field">
                    <span>题目名称</span>
                    <input
                      v-model="form.title"
                      class="ws-input"
                      type="text"
                      placeholder="例如：统计列表中所有正数的和"
                    />
                  </label>
                  <div class="two-col">
                    <div class="ws-field">
                      <label for="prob-difficulty">难度</label>
                      <WsSelect
                        id="prob-difficulty"
                        v-model="form.difficulty"
                        :options="DIFFICULTY_CHOICES"
                        aria-label="难度"
                        :disabled="busy || isArchived"
                      />
                    </div>
                    <label class="ws-field">
                      <span>标签（逗号分隔）</span>
                      <input
                        v-model="form.tags"
                        class="ws-input"
                        type="text"
                        placeholder="列表, 字符串, 循环"
                      />
                    </label>
                  </div>
                  <label class="ws-field">
                    <span>入口函数名</span>
                    <input
                      v-model="form.function_name"
                      class="ws-input ws-mono"
                      type="text"
                      placeholder="solution"
                      :aria-invalid="Boolean(jsonErrors.function_name)"
                    />
                    <span class="ws-help">判题时调用的 Python 函数名，默认 solution；须为合法标识符。</span>
                    <span v-if="jsonErrors.function_name" class="ws-error" role="alert">
                      {{ jsonErrors.function_name }}
                    </span>
                  </label>
                  <label class="ws-field">
                    <span>题目描述</span>
                    <textarea
                      v-model="form.prompt"
                      class="ws-textarea"
                      rows="5"
                      placeholder="描述输入、输出与边界条件"
                    ></textarea>
                  </label>
                  <div class="code-field-box">
                    <div class="code-field-head">
                      <span>初始代码</span>
                      <button
                        type="button"
                        class="ws-link"
                        @click="copyText(form.starter_code, '初始代码')"
                      >
                        <AppIcon name="copy" :size="14" aria-hidden="true" />复制
                      </button>
                    </div>
                    <label class="ws-field code-field-label">
                      <span class="ws-sr-only">初始代码</span>
                      <textarea
                        v-model="form.starter_code"
                        class="code-textarea ws-mono"
                        rows="5"
                        :placeholder="`def ${(form.function_name || '').trim() || 'solution'}(values):\n    pass`"
                      ></textarea>
                    </label>
                  </div>
                </section>

                <!-- Tab 2: 测试用例 -->
                <section v-show="activeTab === 'cases'" class="tab-section" aria-label="测试用例">
                  <h2 class="ws-section-title">判题用例</h2>
                  <p v-if="isNew" class="ws-alert is-info">
                    建议先点击右上角「保存」创建草稿后再配置测试用例与 AI 评分标准；若直接填写并在发布时确认，也会先保存草稿。
                  </p>

                  <div class="code-field-box">
                    <div class="code-field-head">
                      <span class="case-head-title">
                        公开用例 · JSON
                        <span class="ws-badge is-primary">学生可见</span>
                      </span>
                      <button
                        type="button"
                        class="ws-link"
                        @click="copyText(form.public_cases, '公开用例')"
                      >
                        <AppIcon name="copy" :size="14" aria-hidden="true" />复制
                      </button>
                    </div>
                    <label class="ws-field code-field-label">
                      <span class="ws-sr-only">公开用例（JSON 数组）</span>
                      <textarea
                        v-model="form.public_cases"
                        :readonly="caseLocks.public_cases"
                        class="code-textarea ws-mono"
                        rows="5"
                        placeholder='[{"args": [[1, -2, 3]], "expected": 4}]'
                      ></textarea>
                      <span v-if="caseLocks.public_cases" class="ws-help case-msg">
                        历史用例含特殊类型，仅供只读查看；保存其他字段时会原样保留。
                      </span>
                      <span v-if="jsonErrors.public_cases" class="ws-error case-msg" role="alert">
                        {{ jsonErrors.public_cases }}
                      </span>
                    </label>
                  </div>

                  <div class="code-field-box is-hidden-cases">
                    <div class="code-field-head is-hidden-head">
                      <span class="case-head-title">
                        <AppIcon name="lock" :size="14" aria-hidden="true" />
                        隐藏用例 · 仅管理员
                        <span class="ws-badge is-warning">学生不可见</span>
                      </span>
                      <button
                        type="button"
                        class="ws-link"
                        @click="copyText(form.hidden_tests, '隐藏测试')"
                      >
                        <AppIcon name="copy" :size="14" aria-hidden="true" />复制
                      </button>
                    </div>
                    <label class="ws-field code-field-label">
                      <span class="ws-sr-only">隐藏测试（JSON 数组）</span>
                      <textarea
                        v-model="form.hidden_tests"
                        :readonly="caseLocks.hidden_tests"
                        class="code-textarea ws-mono"
                        rows="5"
                        placeholder='[{"args": [[]], "expected": 0}]'
                      ></textarea>
                      <span v-if="caseLocks.hidden_tests" class="ws-help case-msg">
                        历史用例含特殊类型，仅供只读查看；保存其他字段时会原样保留。
                      </span>
                      <span v-if="jsonErrors.hidden_tests" class="ws-error case-msg" role="alert">
                        {{ jsonErrors.hidden_tests }}
                      </span>
                    </label>
                  </div>

                  <label class="ws-field">
                    <span>参考解法</span>
                    <textarea
                      v-model="form.reference_solution"
                      class="ws-textarea ws-mono"
                      rows="5"
                      placeholder="用于生成 AI 评分标准的参考实现"
                    ></textarea>
                  </label>

                  <label class="ws-field">
                    <span>评分侧重（JSON，可选）</span>
                    <textarea
                      v-model="form.teacher_constraints"
                      class="ws-textarea ws-mono"
                      rows="3"
                      placeholder='{"focus": ["边界条件", "复杂度"]}'
                    ></textarea>
                    <span v-if="jsonErrors.teacher_constraints" class="ws-error" role="alert">
                      {{ jsonErrors.teacher_constraints }}
                    </span>
                  </label>

                  <p class="ws-alert neutral-note">
                    修改用例后请重新检查评分版本。历史提交仍保留提交时的原模式与成绩。
                  </p>
                </section>
              </fieldset>

              <!-- Tab 3: AI 评分标准 -->
              <section v-show="activeTab === 'ai'" class="tab-section" aria-label="AI 评分标准">
                <h2 class="ws-section-title">AI 评分标准</h2>
                <p class="ws-help">
                  生成草稿 → 微调 / 试判 → 保存并启用。只有启用评分版本后，AI 综合判题才会使用该题。
                </p>
                <AISetupPanel
                  v-if="hasId && form.reference_solution"
                  kind="practice_problem"
                  :question-id="problemId"
                  :reference-solution="form.reference_solution"
                  grading-mode="active"
                  @enabled="loadPreflight"
                />
                <PracticeNotice v-else-if="!hasId" tone="info" title="保存草稿后可配置 AI 评分标准">
                  请先保存题目草稿，再在「测试用例」中填写参考解法并生成评分标准。
                </PracticeNotice>
                <PracticeNotice v-else tone="info" title="请先填写参考解法">
                  参考解法是生成评分标准的必要输入，请先在「测试用例」页签补充并保存。
                </PracticeNotice>
              </section>
            </div>

            <aside class="edit-rail" aria-label="运行限制与发布要求">
              <fieldset class="edit-fieldset" :disabled="busy || isArchived">
                <section class="rail-section">
                  <h2 class="ws-section-title">运行限制</h2>
                  <label class="ws-field">
                    <span>时间限制（毫秒）</span>
                    <input
                      v-model.number="form.time_limit_ms"
                      class="ws-input ws-mono"
                      type="number"
                      min="500"
                      max="60000"
                    />
                  </label>
                  <label class="ws-field">
                    <span>内存限制（KB）</span>
                    <input
                      v-model.number="form.memory_limit_kb"
                      class="ws-input ws-mono"
                      type="number"
                      min="16384"
                      max="2097152"
                    />
                  </label>
                </section>
              </fieldset>

              <section class="rail-section rail-reqs">
                <h3>发布要求</h3>
                <p class="ws-help">
                  <template v-if="isNew">保存草稿后再添加用例、配置评分标准。</template>
                  <template v-else>
                    普通判题需提供有效隐藏测试。切换 AI 综合判题前，需先锁定评分标准并启用评分版本。
                  </template>
                </p>
                <RouterLink to="/admin/practice/settings" class="ws-link rail-link">
                  查看预检清单 <AppIcon name="chevron-right" :size="15" aria-hidden="true" />
                </RouterLink>
              </section>
            </aside>
          </div>
        </DashboardAsyncState>
      </template>

      <WsDialog
        :model-value="Boolean(pendingAction)"
        :title="pendingAction === 'publish' ? '发布练习题' : '归档练习题'"
        size="confirm"
        :danger="pendingAction === 'archive'"
        :busy="actionBusy"
        :close-on-backdrop="false"
        @update:model-value="(val) => !val && !busy && (pendingAction = '')"
      >
        <p class="confirm-msg">
          <template v-if="pendingAction === 'publish'">
            确认后将保存当前内容并发布，学生可在练习中心看到《{{ form.title }}》。
          </template>
          <template v-else>
            归档后学生不再看到《{{ form.title }}》，历史提交与成绩保留。
          </template>
        </p>
        <template #footer>
          <button type="button" class="ws-btn" data-cancel :disabled="busy" @click="pendingAction = ''">取消</button>
          <button
            type="button"
            class="ws-btn"
            :class="pendingAction === 'archive' ? 'ws-btn-danger' : 'ws-btn-primary'"
            :disabled="busy"
            @click="confirmAction"
          >
            {{ actionBusy ? '处理中…' : (pendingAction === 'publish' ? '发布' : '归档') }}
          </button>
        </template>
      </WsDialog>
    </section>
  </AppLayout>
</template>

<style scoped>
.problem-edit { display: flex; flex-direction: column; gap: 18px; }
.head-meta { gap: 8px 10px; }
.status-text.is-published { color: var(--ws-primary); font-weight: 500; }
.status-text.is-draft { color: var(--ws-warning); font-weight: 500; }
.status-text.is-archived { color: var(--ws-muted); }

.edit-split {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 300px;
  gap: 36px;
  align-items: start;
  padding-top: 4px;
}
.edit-main { min-width: 0; }
.edit-fieldset { border: 0; margin: 0; padding: 0; min-width: 0; }
.tab-section { display: flex; flex-direction: column; gap: 16px; min-width: 0; }
.two-col { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }

.code-field-box {
  border: 1px solid var(--ws-border-strong);
  border-radius: var(--ws-radius);
  overflow: hidden;
  background: var(--ws-canvas);
}
.code-field-box.is-hidden-cases { border-color: var(--ws-warning-line); }
.code-field-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 9px 14px;
  border-bottom: 1px solid var(--ws-border);
  background: var(--ws-surface-subtle);
  color: var(--ws-muted);
  font-size: var(--ws-secondary-size);
}
.code-field-head.is-hidden-head {
  background: var(--ws-warning-bg);
  border-bottom-color: var(--ws-warning-line);
  color: var(--ws-warning);
}
.case-head-title { display: inline-flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.code-field-label { gap: 0; }
.code-textarea {
  width: 100%;
  min-height: 112px;
  padding: 12px 14px;
  border: 0;
  background: var(--ws-canvas);
  color: var(--ws-ink);
  font-size: 13px;
  line-height: 1.65;
  resize: vertical;
  outline: none;
}
.code-textarea[readonly] { background: var(--ws-surface-subtle); color: var(--ws-muted); }
.case-msg { padding: 8px 14px; border-top: 1px solid var(--ws-border-soft); }

.neutral-note {
  margin: 0;
  border-left-color: var(--ws-muted);
  background: var(--ws-surface-subtle);
  color: var(--ws-ink);
}

.edit-rail {
  padding-left: 28px;
  border-left: 1px solid var(--ws-border);
  display: flex;
  flex-direction: column;
  gap: 24px;
  min-width: 0;
}
.rail-section { display: flex; flex-direction: column; gap: 14px; }
.rail-section h3 { margin: 0; font-size: 14px; font-weight: 600; color: var(--ws-ink); }
.rail-reqs { padding-top: 20px; border-top: 1px solid var(--ws-border); gap: 8px; }
.rail-link { margin-top: 4px; }
.confirm-msg { margin: 0; line-height: 1.65; }

@media (max-width: 960px) {
  .edit-split { grid-template-columns: 1fr; gap: 24px; }
  .edit-rail { padding-left: 0; padding-top: 20px; border-left: 0; border-top: 1px solid var(--ws-border); }
}
@media (max-width: 640px) {
  .two-col { grid-template-columns: 1fr; }
}
</style>
