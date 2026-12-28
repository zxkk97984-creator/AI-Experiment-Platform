<script setup>
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { randomUuid } from '../../utils/randomUuid.js'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { labsAPI } from '../../api/labs.js'
import { useAppStore } from '../../stores/app.js'
import { useExperimentStore } from '../../stores/experiment.js'
import WsDialog from '../workspace/WsDialog.vue'
import LabRunCard from './LabRunCard.vue'
import LabSubmissionFeedback from './LabSubmissionFeedback.vue'
import LabRunComparison from './LabRunComparison.vue'
import LabLeaderboard from './LabLeaderboard.vue'
import { downloadLabFile, errorMessage, isActive, statusLabel, taskLabels, metricLabels } from './labHelpers.js'
import './labs.css'

const props = defineProps({ staged: Boolean })
const emit = defineEmits(['enabled'])
const store = useExperimentStore()
const app = useAppStore()

const overview = ref(null)
const loading = ref(true)
const error = ref('')
const overviewError = ref('')
const overviewGuard = createLatestRequestGuard()
const busy = ref(false)
const selectedArtifact = ref(null)
const previewArtifactId = ref(null)
const device = ref('cpu')
const detailId = ref(null)
const feedbackPanel = ref(null)
const comparisonPanel = ref(null)
const feedbackSection = ref(null)
const deleteTarget = ref(null)
const submitConfirmOpen = ref(false)
const showArtifactFiles = ref(true)

const selectedGrade = (data) => data?.submissions?.find((item) => item.id === detailId.value)?.grade?.id
const config = computed(() => overview.value?.assessment?.config || {})
const artifacts = computed(() => overview.value?.artifacts || [])
const selectedArtifactObj = computed(() => artifacts.value.find((a) => a.id === selectedArtifact.value) || null)
const previewArtifact = computed(() => previewArtifactId.value == null
  ? selectedArtifactObj.value
  : artifacts.value.find(a => a.id === previewArtifactId.value))
const runs = computed(() => overview.value?.runs || [])
const submissions = computed(() => overview.value?.submissions || [])

const activeTraining = computed(() => runs.value.some((r) => ['train', 'training'].includes(r.kind) && isActive(r.status)))
const activeEvaluation = computed(() => runs.value.some((r) => r.kind === 'evaluate' && isActive(r.status)))
const activeValidation = computed(() => runs.value.some((r) => r.kind === 'public_validate' && isActive(r.status)))
const publicValidationCount = computed(() => runs.value.filter((r) => r.kind === 'public_validate').length)
const completedRunCount = computed(() => runs.value.filter((r) => ['succeeded', 'completed'].includes(r.status)).length)

const remainingAttempts = computed(() => {
  if (!overview.value) return 0
  return Math.max(0, Number(overview.value.max_submissions || 0) - Number(overview.value.attempts_used || 0))
})

const remainingAfterSubmit = computed(() => Math.max(0, remainingAttempts.value - 1))
const gradeSelectionLabel = computed(() => (
  config.value.grade_selection === 'latest' ? '取最后一次成绩' : '取同标准最高分'
))

const activeSubmission = computed(() => submissions.value.find((s) => s.id === detailId.value) || null)
const activeSubmissionArtifactLabel = computed(() => {
  const sub = activeSubmission.value
  const aid = sub?.artifact_id ?? sub?.run?.artifact_id ?? sub?.run?.result?.artifact_id
  return aid != null ? `成果 #${aid}` : ''
})

function isArtifactInUse(artifact) {
  if (!artifact) return false
  if (artifact.in_use === true || artifact.referenced === true || artifact.is_referenced === true) return true
  if (runs.value.some((r) => isActive(r.status) && (r.artifact_id === artifact.id || r.result?.artifact_id === artifact.id))) {
    return true
  }
  if (submissions.value.some((s) => (
    s.artifact_id === artifact.id || s.run?.artifact_id === artifact.id || s.run?.result?.artifact_id === artifact.id
  ))) {
    return true
  }
  return false
}

function artifactStatusText(artifact) {
  if (artifact.compatible === false) return '旧版本'
  if (artifact.status === 'ready') return '可用'
  return statusLabel(artifact.status)
}

function artifactStatusTone(artifact) {
  if (artifact.compatible === false) return 'is-muted'
  if (artifact.status === 'ready') return 'is-primary'
  if (artifact.status === 'failed' || artifact.status === 'timed_out') return 'is-danger'
  return 'is-warning'
}

function canSelectArtifact(artifact) {
  return artifact.status === 'ready' && artifact.compatible !== false
}

const canSubmit = computed(() => (
  isCurrentRecord() && !store.recordReadOnly && overview.value?.enabled === true && !overviewError.value
  && !activeEvaluation.value && !busy.value && !store.submitting
  && overview.value.attempts_used < overview.value.max_submissions
  && (config.value.task_type === 'notebook'
    || artifacts.value.some((a) => a.id === selectedArtifact.value && a.status === 'ready' && a.compatible !== false))
))

let timer
let disposed = false
let polls = 0
let requestId = null
let requestKey = null
let lastLoadedAt = 0
let lastReturnRefreshAt = 0

// NotebookPlayer 按 recordId 重建面板。等待保存或网络响应时，store 可能已经切到别的记录。
const recordId = store.recordId
const isCurrentRecord = () => !disposed && store.recordId === recordId

async function load({ silent = false } = {}) {
  if (!isCurrentRecord()) return
  const token = overviewGuard.begin()
  const current = () => isCurrentRecord() && overviewGuard.isLatest(token)
  clearTimeout(timer)
  if (!silent) error.value = ''
  try {
    const { data } = await labsAPI.getOverview(recordId)
    if (!current()) return
    overviewError.value = ''
    lastLoadedAt = Date.now()
    const gradeChanged = selectedGrade(overview.value) !== selectedGrade(data)
    overview.value = data
    if (!data.artifacts?.some(a => a.id === previewArtifactId.value)) previewArtifactId.value = null
    // 原地刷新已打开的反馈面板，保留学生尚未提交的复核原因输入。
    if (data.enabled && (!silent || gradeChanged)) feedbackPanel.value?.reload()
    store.cellCheckTargets = [...new Set((data.assessment?.config?.cell_checks || []).map((c) => c.cell_id))]
    emit('enabled', Boolean(data.enabled))
    if (!data.enabled) return
    if (!selectedArtifact.value || !data.artifacts?.some((a) => a.id === selectedArtifact.value && a.compatible !== false)) {
      selectedArtifact.value = data.artifacts?.find((a) => a.status === 'ready' && a.compatible !== false)?.id || null
    }
    if ((data.runs?.some((r) => isActive(r.status)) || data.artifacts?.some((a) => isActive(a.status))) && polls++ < 1440) {
      timer = setTimeout(() => load({ silent: true }), 5000)
    }
  } catch (e) {
    if (!current()) return
    // 仅初次 404 兼容没有实验模块的旧部署。已有状态刷新失败时，不允许用旧次数再次提交。
    if (e.response?.status === 404 && !overview.value) return
    overviewError.value = overview.value
      ? '任务状态未更新，显示的是上次结果。请刷新后再正式提交。'
      : errorMessage(e, '实验任务状态加载失败，请重试')
  } finally {
    if (current()) loading.value = false
  }
}

async function action(fn) {
  if (busy.value || !isCurrentRecord()) return
  busy.value = true
  error.value = ''
  try { await fn() }
  catch (e) {
    if (!isCurrentRecord()) return
    error.value = errorMessage(e)
    app.showToast(error.value, 'error')
  }
  finally { busy.value = false }
}

async function saveNotebook() {
  if (store.conflict || !(await store.flushSave()) || store.dirty) {
    throw new Error('请先保存 Notebook 并解决版本冲突')
  }
}

function requestFor(key) {
  if (requestKey !== key || !requestId) { requestKey = key; requestId = randomUuid() }
  return requestId
}

async function train() {
  if (store.recordReadOnly) return
  await action(async () => {
    await saveNotebook()
    if (!isCurrentRecord()) return
    await labsAPI.train(recordId, {
      expected_record_revision: store.recordRevision,
      device: device.value,
      client_request_id: requestFor(`train-${recordId}-${store.recordRevision}-${device.value}`),
    })
    requestId = null
    polls = 0
    await load()
    if (isCurrentRecord()) app.showToast('训练已加入队列，离开页面后任务仍会继续', 'success')
  })
}

async function upload(event) {
  const file = event.target.files?.[0]
  if (!file) return
  if (store.recordReadOnly) {
    event.target.value = ''
    return
  }
  await action(async () => {
    await saveNotebook()
    if (!isCurrentRecord()) return
    const { data } = await labsAPI.uploadArtifact(recordId, file, store.recordRevision)
    selectedArtifact.value = data.id
    previewArtifactId.value = null
    polls = 0
    await load()
    if (isCurrentRecord()) app.showToast('成果已上传，正在校验', 'success')
  })
  event.target.value = ''
}

async function validate() {
  if (store.recordReadOnly) return
  await action(async () => {
    await labsAPI.validate(recordId, {
      artifact_id: selectedArtifact.value,
      client_request_id: requestFor(`validate-${recordId}-${selectedArtifact.value}`),
    })
    requestId = null
    polls = 0
    await load()
    if (isCurrentRecord()) app.showToast('公开验证已加入队列，不计入正式提交次数', 'success')
  })
}

async function openSubmitConfirm() {
  if (props.staged || !canSubmit.value || submitConfirmOpen.value) return
  if (Date.now() - lastLoadedAt > 30_000 || overviewError.value) {
    await load()
    if (!isCurrentRecord() || !canSubmit.value) return
  }
  submitConfirmOpen.value = true
}

function closeSubmitConfirm() {
  if (busy.value || store.submitting) return
  submitConfirmOpen.value = false
}

async function confirmAndSubmit() {
  if (props.staged || !canSubmit.value) return
  submitConfirmOpen.value = false
  await submit()
}

async function submit() {
  if (props.staged || !canSubmit.value) return
  await action(async () => {
    const ok = await store.submitExperiment({
      artifact_id: config.value.task_type === 'notebook' ? undefined : selectedArtifact.value,
    })
    if (ok) { polls = 0; await load() }
  })
}

function showSubmission(id) {
  detailId.value = id
  feedbackSection.value?.scrollIntoView?.({ behavior: 'smooth', block: 'nearest' })
}

function openComparison() {
  comparisonPanel.value?.openAndLoad?.()
}

async function cancel(id) {
  if (store.recordReadOnly) return
  await action(async () => { await labsAPI.cancelRun(id); await load() })
}

async function deleteArtifact() {
  if (store.recordReadOnly || !deleteTarget.value) return
  await action(async () => {
    await labsAPI.deleteArtifact(deleteTarget.value.id)
    deleteTarget.value = null
    await load()
    if (isCurrentRecord()) app.showToast('成果已删除，存储额度已释放', 'success')
  })
}

async function moreFiles(artifact) {
  await action(async () => {
    const page = Math.floor((artifact.files?.length || 0) / 50) + 1
    const { data } = await labsAPI.artifactFiles(artifact.id, page)
    artifact.files = [...artifact.files, ...data.items]
    artifact.files_truncated = artifact.files.length < data.total
  })
}

async function download(file) {
  await action(() => downloadLabFile(labsAPI, file))
}

function onReturnCheck() {
  if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
  if (!isCurrentRecord() || busy.value || loading.value) return
  if (!overview.value?.enabled && !overviewError.value) return
  const now = Date.now()
  if (now - lastReturnRefreshAt < 3000) return
  lastReturnRefreshAt = now
  load({ silent: true })
}

onMounted(() => {
  load()
  if (typeof window !== 'undefined') {
    window.addEventListener('focus', onReturnCheck)
  }
  if (typeof document !== 'undefined') {
    document.addEventListener('visibilitychange', onReturnCheck)
  }
})

onBeforeUnmount(() => {
  disposed = true
  clearTimeout(timer)
  overviewGuard.invalidate()
  if (typeof window !== 'undefined') {
    window.removeEventListener('focus', onReturnCheck)
  }
  if (typeof document !== 'undefined') {
    document.removeEventListener('visibilitychange', onReturnCheck)
  }
  if (recordId === store.recordId) emit('enabled', false)
})

defineExpose({ submit, canSubmit, load })
</script>

<template>
  <section
    v-if="overview?.enabled || overviewError || error"
    id="lab-student-section"
    class="lab-panel lab-student-panel"
    aria-label="实验训练与评测"
    :aria-busy="loading"
  >
    <div v-if="overviewError || error" class="ws-alert is-danger lab-error-bar" role="alert">
      <span>{{ error || overviewError }}</span>
      <button type="button" class="ws-btn ws-btn-sm ws-btn-ghost" @click="polls = 0; load()">重试加载</button>
    </div>

    <template v-if="overview?.enabled">
      <div class="lab-top-bar">
        <div class="lab-top-title">
          <h2 class="ws-section-title">训练与评测</h2>
          <span class="ws-badge">{{ taskLabels[config.task_type] }} · 第 {{ overview.assessment.version }} 版</span>
        </div>
        <button type="button" class="ws-btn ws-btn-sm ws-btn-ghost" :disabled="busy" @click="polls = 0; load()">
          刷新任务与成绩
        </button>
      </div>

      <p v-if="config.requirements" class="lab-req">{{ config.requirements }}</p>

      <!-- S22 双向工作区：左侧训练与公开验证，右侧正式评测汇总 -->
      <div class="lab-workspace" :class="{ 'is-single': staged }">
        <div class="lab-main-col">
          <!-- 训练成果与文件 -->
          <div v-if="config.task_type !== 'notebook'" class="lab-block">
            <h3 class="lab-block-title">训练成果</h3>
            <p class="ws-help">后台从头运行 Notebook。离开本页后仍可查看训练结果。</p>

            <div v-if="artifacts.length" class="ws-table-wrap artifact-table-wrap">
              <table class="ws-table is-stackable artifact-table">
                <thead>
                  <tr>
                    <th style="width: 12%">选择</th>
                    <th style="width: 40%">训练记录</th>
                    <th style="width: 22%">状态</th>
                    <th class="is-actions" style="width: 26%">操作</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="artifact in artifacts" :key="artifact.id">
                    <td data-label="选择">
                      <input
                        v-model="selectedArtifact"
                        @change="previewArtifactId = null"
                        type="radio"
                        :name="`lab-artifact-${recordId}`"
                        :value="artifact.id"
                        :disabled="busy || store.recordReadOnly || !canSelectArtifact(artifact)"
                        :aria-label="`选择成果 #${artifact.id}`"
                      />
                    </td>
                    <td data-label="训练记录">
                      <strong class="artifact-title ws-mono">
                        成果 #{{ artifact.id }} · {{ artifact.source === 'external' ? '外部上传' : '平台训练' }}
                      </strong>
                      <small v-if="artifact.error" class="artifact-err">{{ artifact.error }}</small>
                    </td>
                    <td data-label="状态">
                      <span class="artifact-status" :class="artifactStatusTone(artifact)">
                        {{ artifactStatusText(artifact) }}
                      </span>
                      <span v-if="isArtifactInUse(artifact)" class="ws-badge in-use-tag">已引用</span>
                    </td>
                    <td data-label="操作" class="is-actions">
                      <div class="artifact-actions">
                        <button
                          v-if="artifact.files?.length"
                          type="button"
                          class="ws-link"
                          @click="previewArtifactId = artifact.id; showArtifactFiles = true"
                        >
                          查看文件
                        </button>
                        <button
                          type="button"
                          class="ws-link is-danger-link"
                          :disabled="busy || store.recordReadOnly || isActive(artifact.status) || isArtifactInUse(artifact)"
                          :title="store.recordReadOnly ? '当前记录为只读状态，无法删除成果' : isArtifactInUse(artifact) ? '已被正式提交或运行任务引用，无法删除' : '删除成果'"
                          @click="deleteTarget = artifact"
                        >
                          删除成果
                        </button>
                      </div>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p v-else class="ws-help empty-artifact">尚未生成可用训练成果。请先点击“保存并开始训练”。</p>

            <div v-if="previewArtifact && showArtifactFiles && (previewArtifact.files?.length || previewArtifact.error || previewArtifact.source === 'external')" class="selected-files">
              <strong>成果 #{{ previewArtifact.id }} 的文件</strong>
              <span v-if="previewArtifact.id !== selectedArtifact" class="ws-help">（仅预览）</span>
              <p v-if="previewArtifact.error" class="ws-alert is-danger">{{ previewArtifact.error }}</p>
              <p v-if="previewArtifact.source === 'external'" class="ws-help">
                外部训练日志为学生提供；成绩以平台独立评测为准。
              </p>
              <ul v-if="previewArtifact.files?.length" class="lab-files">
                <li v-for="file in previewArtifact.files" :key="file.id">
                  <button type="button" class="ws-btn ws-btn-sm ws-btn-ghost" :disabled="busy" @click="download(file)">
                    {{ file.path }}
                  </button>
                </li>
              </ul>
              <button
                v-if="previewArtifact.files_truncated"
                type="button"
                class="ws-btn ws-btn-sm ws-btn-text"
                :disabled="busy"
                @click="moreFiles(previewArtifact)"
              >
                加载更多文件（{{ previewArtifact.files.length }}/{{ previewArtifact.file_count }}）
              </button>
            </div>

            <div class="train-actions">
              <label v-if="config.gpu_environment_version_id" class="device-field">
                <span>训练设备</span>
                <select v-model="device" class="ws-input device-select" :disabled="busy || store.recordReadOnly">
                  <option value="cpu">CPU</option>
                  <option value="gpu">GPU</option>
                </select>
              </label>
              <button
                type="button"
                class="ws-btn"
                :disabled="busy || store.recordReadOnly || activeTraining || store.conflict"
                @click="train"
              >
                {{ activeTraining ? '已有训练任务进行中' : '保存并开始训练' }}
              </button>
              <button
                v-if="artifacts.length"
                type="button"
                class="ws-btn ws-btn-ghost"
                @click="showArtifactFiles = !showArtifactFiles"
              >
                {{ showArtifactFiles ? '收起成果文件' : '管理成果文件' }}
              </button>
            </div>

            <details v-if="config.allow_external && !config.require_platform_training" class="lab-fold">
              <summary>上传外部训练成果</summary>
              <p class="ws-help">
                上传 ZIP，包含训练代码或 Notebook、predict.py、模型及预处理文件。入口参数为 --input 样本清单 --model-dir 模型目录 --output 预测文件 --device cpu；输出 sample_id,prediction CSV。上传成果须与本次 Notebook 对应，外部日志会标记为学生提供。
              </p>
              <label class="ws-field upload-field">
                <span>成果 ZIP</span>
                <input type="file" accept=".zip" class="ws-input" :disabled="busy || store.recordReadOnly" @change="upload" />
              </label>
            </details>
          </div>

          <!-- 公开验证（独立分区，绝不计入正式提交次数） -->
          <div v-if="config.task_type !== 'notebook'" class="lab-block">
            <h3 class="lab-block-title">公开验证</h3>
            <p class="ws-help">使用公开数据检验模型。此操作不计入正式提交次数。</p>
            <div class="validate-row">
              <button
                type="button"
                class="ws-btn validate-btn"
                :disabled="busy || store.recordReadOnly || activeValidation || !selectedArtifactObj || !canSelectArtifact(selectedArtifactObj)"
                @click="validate"
              >
                {{ activeValidation ? '公开验证进行中…' : '公开验证（不占提交次数）' }}
              </button>
              <span v-if="publicValidationCount > 0" class="ws-help ws-mono">
                已执行 {{ publicValidationCount }} 次公开验证（不计入正式次数）
              </span>
            </div>
          </div>

          <!-- 公开评分标准 & 教学数据 -->
          <div class="lab-block lab-folds">
            <details class="lab-fold">
              <summary>公开评分标准</summary>
              <p v-if="config.task_type !== 'notebook'" class="ws-help">
                {{ metricLabels[config.metric] }}：零分基线 {{ config.zero_baseline }}，满分目标 {{ config.full_target }}，区间内线性折算。
              </p>
              <div v-for="criterion in config.criteria || []" :key="criterion.id" class="criterion-row">
                <strong>{{ criterion.name }} · {{ criterion.max_score }} 分</strong>
                <p>{{ criterion.description }}</p>
                <ul v-if="criterion.levels?.length">
                  <li v-for="level in criterion.levels" :key="level.id">{{ level.points }} 分：{{ level.description }}</li>
                </ul>
              </div>
            </details>

            <details v-if="overview.dataset" class="lab-fold">
              <summary>教学数据：{{ overview.dataset.name }}</summary>
              <p class="ws-help">
                训练数据位于 /course/train，公开验证数据位于 /course/validation；各目录包含 samples.csv 与 labels.csv，通过 sample_id 关联。
              </p>
              <ul class="lab-files">
                <li v-for="file in overview.dataset.files || []" :key="file.id">
                  <button type="button" class="ws-btn ws-btn-sm ws-btn-ghost" :disabled="busy" @click="download(file)">
                    {{ file.path }}
                  </button>
                </li>
              </ul>
            </details>
          </div>
        </div>

        <!-- S22 右侧：正式评测汇总与提交入口 -->
        <aside class="lab-aside" aria-label="正式评测汇总">
          <h3 class="lab-block-title">正式评测</h3>
          <dl class="eval-kv">
            <div v-if="config.task_type !== 'notebook'" class="eval-row">
              <dt>当前选择</dt>
              <dd class="ws-mono">
                <template v-if="selectedArtifactObj">成果 #{{ selectedArtifactObj.id }}</template>
                <template v-else>尚未选择</template>
              </dd>
            </div>
            <div class="eval-row">
              <dt>评分标准</dt>
              <dd>第 {{ overview.assessment.version }} 版</dd>
            </div>
            <div class="eval-row">
              <dt>正式提交</dt>
              <dd class="ws-mono">已用 {{ overview.attempts_used }} / {{ overview.max_submissions }} 次</dd>
            </div>
            <div class="eval-row">
              <dt>计分方式</dt>
              <dd>{{ gradeSelectionLabel }}</dd>
            </div>
            <div v-if="overview.score != null" class="eval-row">
              <dt>有效成绩</dt>
              <dd class="ws-mono eval-score">当前成绩 {{ overview.score }} 分</dd>
            </div>
          </dl>

          <button
            v-if="!staged"
            type="button"
            class="ws-btn ws-btn-primary lab-submit-btn"
            :disabled="!canSubmit"
            @click="openSubmitConfirm"
          >
            {{ store.submitting ? '提交中…' : activeEvaluation ? '正在评测上次提交…' : '保存并正式提交' }}
          </button>

          <div v-if="submissions.length" class="quick-submissions">
            <h4>已提交的结果</h4>
            <ul>
              <li v-for="s in submissions.slice(0, 5)" :key="s.id">
                <button type="button" class="ws-link" @click="showSubmission(s.id)">
                  <span>第 {{ s.attempt_number }} 次</span>
                  <span class="ws-mono">
                    {{ (s.grade?.total ?? s.score) == null ? '查看进度' : `${s.grade?.total ?? s.score} 分` }} ›
                  </span>
                </button>
              </li>
            </ul>
          </div>
        </aside>
      </div>

      <!-- S24 提交与反馈 -->
      <section v-if="submissions.length" id="lab-feedback-section" ref="feedbackSection" class="lab-feedback-block" aria-label="提交与反馈">
        <h3 class="ws-section-title">提交与反馈</h3>
        <div class="ws-tabs feedback-tabs" role="tablist" aria-label="提交记录切换">
          <button
            v-for="s in submissions"
            :key="s.id"
            type="button"
            role="tab"
            class="ws-tab"
            :class="{ 'is-active': detailId === s.id }"
            :aria-selected="detailId === s.id"
            :disabled="busy"
            @click="showSubmission(s.id)"
          >
            第 {{ s.attempt_number }} 次 · {{ (s.grade?.total ?? s.score) == null ? '查看进度' : `${s.grade?.total ?? s.score} 分` }}
          </button>
        </div>
        <LabSubmissionFeedback
          v-if="detailId"
          ref="feedbackPanel"
          :key="detailId"
          :submission-id="detailId"
          :read-only="store.recordReadOnly"
          :selected-score="overview.score"
          :artifact-label="activeSubmissionArtifactLabel"
          :remaining-attempts="remainingAttempts"
          :can-compare="completedRunCount > 1"
          @compare="openComparison"
        />
        <p v-else class="ws-help" style="margin-top:12px">选择上方任意一次提交以查看已发布的评测明细与教师反馈。</p>
      </section>

      <!-- 比较实验结果 / 排行榜 / 训练与评测记录 -->
      <div class="lab-extras">
        <LabRunComparison ref="comparisonPanel" :runs="runs" />
        <div class="lab-leaderboard-wrap">
          <LabLeaderboard :record-id="store.recordId" />
        </div>
        <details v-if="runs.length" class="lab-fold lab-runs-fold">
          <summary>训练与评测记录（{{ runs.length }}）</summary>
          <p class="ws-help">可比较各次任务的结果、损失曲线与日志。修改代码后请重新训练并选择对应成果。</p>
          <div class="runs-list">
            <LabRunCard v-for="run in runs" :key="run.id" :run="run" :cancellable="!store.recordReadOnly" @cancel="cancel" />
          </div>
        </details>
      </div>
    </template>

    <!-- S23 正式提交确认弹窗 -->
    <WsDialog
      :model-value="submitConfirmOpen"
      :title="config.task_type === 'notebook' ? '正式提交当前 Notebook？' : `提交成果 #${selectedArtifact}？`"
      size="confirm"
      :busy="busy || store.submitting"
      :close-on-backdrop="false"
      @update:model-value="closeSubmitConfirm"
    >
      <dl class="dialog-kv">
        <div class="dialog-kv-row">
          <dt>提交内容</dt>
          <dd class="ws-mono">
            <template v-if="config.task_type === 'notebook'">当前 Notebook 快照</template>
            <template v-else-if="selectedArtifactObj">
              成果 #{{ selectedArtifactObj.id }} · {{ selectedArtifactObj.source === 'external' ? '外部上传' : '平台训练' }}
            </template>
          </dd>
        </div>
        <div class="dialog-kv-row">
          <dt>评分版本</dt>
          <dd>第 {{ overview?.assessment?.version }} 版</dd>
        </div>
        <div class="dialog-kv-row">
          <dt>计分方式</dt>
          <dd>{{ gradeSelectionLabel }}</dd>
        </div>
        <div class="dialog-kv-row">
          <dt>本次提交后</dt>
          <dd class="ws-mono">剩余 {{ remainingAfterSubmit }} 次</dd>
        </div>
      </dl>
      <p class="ws-alert is-warning dialog-warn">
        正式提交将占用 1 次机会，使用{{ gradeSelectionLabel }}。评测进行中请勿重复提交，返回本页将自动核对最新状态。
      </p>
      <template #footer>
        <button type="button" class="ws-btn ws-btn-ghost" data-cancel :disabled="busy || store.submitting" @click="closeSubmitConfirm">
          继续核对
        </button>
        <button
          type="button"
          class="ws-btn ws-btn-primary"
          data-testid="confirm-lab-submit-btn"
          :disabled="busy || store.submitting || !canSubmit"
          @click="confirmAndSubmit"
        >
          {{ store.submitting ? '正在提交…' : '正式提交' }}
        </button>
      </template>
    </WsDialog>

    <!-- 删除成果确认弹窗 -->
    <WsDialog
      :model-value="Boolean(deleteTarget)"
      title="删除实验成果"
      size="confirm"
      danger
      :busy="busy"
      :close-on-backdrop="false"
      @update:model-value="!busy && (deleteTarget = null)"
    >
      <p style="margin:0;color:var(--ws-muted);line-height:1.65">
        删除成果 #{{ deleteTarget?.id }} 的模型、代码与日志？删除后无法恢复，已被提交或任务引用的成果无法删除。
      </p>
      <template #footer>
        <button type="button" class="ws-btn ws-btn-ghost" data-cancel :disabled="busy" @click="deleteTarget = null">
          取消
        </button>
        <button type="button" class="ws-btn ws-btn-danger" :disabled="busy || store.recordReadOnly" @click="deleteArtifact">
          {{ busy ? '删除中…' : '删除成果' }}
        </button>
      </template>
    </WsDialog>
  </section>
</template>

<style scoped>
.lab-student-panel {
  padding: 20px 0 8px;
  margin: 24px 0 0;
  border: 0;
  border-top: 1px solid var(--ws-border, var(--border));
  border-radius: 0;
  background: transparent;
  min-width: 0;
}

.lab-error-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}

.lab-top-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}

.lab-top-title {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.lab-req {
  margin: 0 0 18px;
  color: var(--ws-ink, var(--fg));
  font-size: 14px;
  line-height: 1.65;
}

.lab-workspace {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 304px;
  gap: 32px;
  align-items: start;
}

.lab-workspace.is-single {
  grid-template-columns: minmax(0, 1fr);
}

.lab-main-col {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 24px;
}

.lab-block {
  min-width: 0;
}

.lab-block + .lab-block {
  padding-top: 20px;
  border-top: 1px solid var(--ws-border, var(--border));
}

.lab-block-title {
  margin: 0 0 8px;
  font-family: var(--ws-font-title, var(--font-display));
  font-size: 18px;
  font-weight: 600;
  color: var(--ws-ink, var(--fg));
}

.artifact-table-wrap {
  margin-top: 12px;
}

.artifact-table input[type="radio"] {
  width: auto;
  height: auto;
  min-height: 0;
  margin: 0;
  accent-color: var(--ws-primary, #136548);
}

.artifact-title {
  display: block;
  font-size: 13px;
  font-weight: 600;
  color: var(--ws-ink, var(--fg));
}

.artifact-err {
  display: block;
  margin-top: 2px;
  color: var(--ws-danger, #a23e33);
  font-size: 12px;
}

.artifact-status {
  font-size: 13px;
  font-weight: 500;
}

.artifact-status.is-primary { color: var(--ws-primary, #136548); }
.artifact-status.is-warning { color: var(--ws-warning, #9a5a16); }
.artifact-status.is-danger { color: var(--ws-danger, #a23e33); }
.artifact-status.is-muted { color: var(--ws-muted, var(--muted)); }

.in-use-tag {
  margin-left: 6px;
}

.artifact-actions {
  display: flex;
  justify-content: flex-end;
  align-items: center;
  gap: 12px;
}

.is-danger-link {
  color: var(--ws-muted, var(--muted));
}

.is-danger-link:hover:not(:disabled) {
  color: var(--ws-danger, #a23e33);
}

.is-danger-link:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.empty-artifact {
  margin-top: 10px;
}

.selected-files {
  margin-top: 12px;
  padding: 10px 12px;
  border: 1px solid var(--ws-border, var(--border));
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-sidebar, #f7f7f3);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.train-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  margin-top: 14px;
}

.device-field {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--ws-muted, var(--muted));
}

.device-select {
  width: 96px;
  min-height: var(--ws-btn-h, 37px);
  height: var(--ws-btn-h, 37px);
  padding: 0 8px;
}

.validate-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  margin-top: 12px;
}

.validate-btn {
  border-color: var(--ws-primary, #136548);
  color: var(--ws-primary, #136548);
}

.validate-btn:hover:not(:disabled) {
  background: var(--ws-selected, #e1ebe3);
}

.lab-fold {
  border: 0;
  border-top: 1px solid var(--ws-border, var(--border));
  border-radius: 0;
  padding: 10px 0 4px;
  margin: 0;
}

.lab-folds .lab-fold:first-child {
  border-top: 0;
  padding-top: 0;
}

.lab-fold summary {
  cursor: pointer;
  font-size: 14px;
  font-weight: 600;
  color: var(--ws-ink, var(--fg));
}

.upload-field {
  margin-top: 10px;
}

.criterion-row {
  padding: 10px 0;
  border-top: 1px solid var(--ws-border-soft, var(--border));
  font-size: 13px;
}

.criterion-row:first-of-type {
  border-top: 0;
}

.criterion-row p {
  margin: 4px 0 0;
  color: var(--ws-muted, var(--muted));
}

.criterion-row ul {
  margin: 6px 0 0;
  padding-left: 18px;
  color: var(--ws-muted, var(--muted));
}

/* ── Right Rail: Formal Evaluation ─────────────────────────────────── */
.lab-aside {
  min-width: 0;
  padding-left: 28px;
  border-left: 1px solid var(--ws-border, var(--border));
}

.lab-workspace.is-single .lab-aside {
  padding-left: 0;
  padding-top: 20px;
  border-left: 0;
  border-top: 1px solid var(--ws-border, var(--border));
}

.eval-kv {
  margin: 8px 0 0;
  padding: 0;
}

.eval-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 0;
  border-bottom: 1px solid var(--ws-border, var(--border));
  font-size: 13px;
}

.eval-row dt {
  color: var(--ws-muted, var(--muted));
  flex-shrink: 0;
}

.eval-row dd {
  margin: 0;
  color: var(--ws-ink, var(--fg));
  text-align: right;
  overflow-wrap: anywhere;
}

.eval-score {
  color: var(--ws-primary, #136548);
  font-weight: 600;
}

.lab-submit-btn {
  width: 100%;
  margin-top: 18px;
}

.quick-submissions {
  margin-top: 20px;
}

.quick-submissions h4 {
  margin: 0 0 8px;
  font-size: 13px;
  font-weight: 600;
  color: var(--ws-ink, var(--fg));
}

.quick-submissions ul {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.quick-submissions button {
  width: 100%;
  justify-content: space-between;
  font-size: 13px;
}

/* ── Feedback & Extras ─────────────────────────────────────────────── */
.lab-feedback-block {
  margin-top: 28px;
  padding-top: 22px;
  border-top: 1px solid var(--ws-border, var(--border));
}

.feedback-tabs {
  margin-top: 10px;
}

.lab-extras {
  margin-top: 24px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.lab-leaderboard-wrap :deep(table) {
  border-collapse: separate;
  border-spacing: 0;
}

.runs-list {
  margin-top: 10px;
  display: flex;
  flex-direction: column;
}

.runs-list :deep(pre) {
  max-width: 100%;
  overflow-x: auto;
  border: 1px solid var(--ws-border, var(--border));
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-sidebar, #f7f7f3);
}

.dialog-kv {
  margin: 0;
  padding: 0;
}

.dialog-kv-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 16px;
  padding: 12px 0;
  border-bottom: 1px solid var(--ws-border, var(--border));
  font-size: 14px;
}

.dialog-kv-row dt {
  color: var(--ws-ink, var(--fg));
  font-weight: 500;
}

.dialog-kv-row dd {
  margin: 0;
  color: var(--ws-muted, var(--muted));
  text-align: right;
}

.dialog-warn {
  margin: 16px 0 0;
}

@media (max-width: 960px) {
  .lab-workspace {
    grid-template-columns: minmax(0, 1fr);
    gap: 24px;
  }
  .lab-aside {
    padding-left: 0;
    padding-top: 20px;
    border-left: 0;
    border-top: 1px solid var(--ws-border, var(--border));
  }
}
</style>
