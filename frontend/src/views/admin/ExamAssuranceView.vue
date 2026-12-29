<script setup>
// 考试保障视图（06.2）：场次人数与状态、保存异常/恢复、逐人核对与脱敏回执。
// 管理员 / 任课教师共用受控场次查询服务；无权限或跨班由服务端拒绝并如实提示。
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import { examsAPI } from '../../api/exams.js'
import { opsErrorMessage, requestIdOf } from '../../api/adminMonitoring.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { formatDateTime } from '../../utils/format.js'

const props = defineProps({
  examId: { type: [Number, String], required: true },
})
const router = useRouter()
const route = useRoute()
const isAdminView = computed(() => String(route?.path || '').startsWith('/admin'))
const guard = createLatestRequestGuard()
const loading = ref(false)
const error = ref('')
const forbidden = ref(false)
const detail = ref(null)

const OUTCOME_LABELS = { pending: '待处理', recovered: '已恢复', rejected_by_rule: '按规则拒绝' }

function stamp(value) { return value ? formatDateTime(value, { seconds: true }) : '—' }
function count(key) { return Number(detail.value?.counts?.[key] ?? 0) }
function percent(value) {
  if (value == null) return '无分母'
  return `${(Number(value) * 100).toFixed(1)}%`
}

const statusCard = computed(() => [
  { key: 'expected', label: '应考', hint: `已开考 ${count('started')}` },
  { key: 'in_progress', label: '作答中', hint: `无作答变化 ${count('no_change')}` },
  { key: 'save_abnormal', label: '保存异常', hint: `已恢复答卷 ${count('save_recovered')}` },
  { key: 'timeout_pending', label: '超时待收', hint: `交卷中 ${count('submitted') + count('grading')}` },
  { key: 'pending_grading', label: '待评分', hint: '判题/AI 在途' },
  { key: 'pending_review', label: '待复核', hint: '人工复核队列' },
])

async function load() {
  const token = guard.begin()
  loading.value = true
  error.value = ''
  forbidden.value = false
  try {
    const res = await examsAPI.assurance(props.examId)
    if (!guard.isLatest(token)) return
    detail.value = res.data
  } catch (e) {
    if (!guard.isLatest(token)) return
    const status = e?.response?.status
    if (status === 403 || status === 404) {
      forbidden.value = true
      detail.value = null
      error.value = opsErrorMessage(e, status === 404 ? '考试不存在' : '无权查看该场次的考试保障信息')
      return
    }
    const rid = requestIdOf(e)
    const message = opsErrorMessage(e, '无法读取考试保障视图')
    error.value = rid ? `${message}（请求编号 ${rid}）` : message
  } finally {
    if (guard.isLatest(token)) loading.value = false
  }
}

function go(path, query) { router.push({ path, query }) }

function goPrimaryView() {
  if (isAdminView.value) {
    go('/admin/monitoring', { tab: 'exams', exam: String(props.examId) })
  } else {
    go('/teacher/exams/' + props.examId + '/proctor')
  }
}

watch(() => props.examId, () => { load() })
onMounted(load)

defineExpose({ load, detail, error, loading, forbidden })
</script>

<template>
  <AppLayout mobile-title="考试保障" content-mode="workspace">
    <div class="ea-page">
      <header class="ws-page-head ea-head">
        <div>
          <p class="ws-page-sub">场次保障视图 · 保存异常与恢复明细按请求编号与答卷定位</p>
          <h1 class="ws-page-title">{{ detail?.title ? `${detail.title} · 考试保障` : '考试保障' }}</h1>
        </div>
        <div class="ws-page-actions ea-actions">
          <button type="button" class="ws-btn ws-btn-sm" @click="goPrimaryView">{{ isAdminView ? '返回运行监控' : '监考视图' }}</button>
          <button type="button" class="ws-btn ws-btn-sm" :disabled="loading" @click="load">刷新</button>
        </div>
      </header>

      <div v-if="loading && !detail" class="ea-state" role="status">正在加载考试保障数据…</div>
      <div v-else-if="forbidden" class="ws-alert is-danger" role="alert">
        <span>{{ error }}</span>
        <button type="button" class="ws-btn ws-btn-sm" @click="load">重试</button>
      </div>
      <div v-else-if="error && !detail" class="ws-alert is-danger" role="alert">
        <span>{{ error }}</span>
        <button type="button" class="ws-btn ws-btn-sm" @click="load">重试</button>
      </div>
      <template v-else-if="detail">
        <div v-if="error" class="ws-alert is-danger" role="alert">
          <span>刷新失败：{{ error }}（以下为上次成功读取的数据）</span>
          <button type="button" class="ws-btn ws-btn-sm" @click="load">重试</button>
        </div>
        <p v-if="detail.alerts?.has_pending_anomaly" class="ws-alert is-warning">
          有 {{ count('save_abnormal') }} 份答卷存在未恢复的保存异常，请核对回执或联系学生重试保存。
        </p>
        <p v-if="detail.alerts?.has_timeout_pending" class="ws-alert is-warning">
          有 {{ count('timeout_pending') }} 份答卷超过截止时间仍处于作答中，等待自动收卷或人工处理。
        </p>

        <div class="ea-stat-grid">
          <div v-for="card in statusCard" :key="card.key" class="ea-stat" :data-count="card.key">
            <span class="ws-muted">{{ card.label }}</span>
            <strong class="ws-mono">{{ count(card.key) }}</strong>
            <small>{{ card.hint }}</small>
          </div>
        </div>

        <section class="ea-card">
          <h2 class="ws-section-title">保存失败率口径</h2>
          <dl class="ea-kv">
            <div><dt>保存请求失败率</dt><dd>{{ percent(detail.rates?.save_request_failure_rate) }}</dd></div>
            <div><dt>逐题失败率</dt><dd>{{ percent(detail.rates?.item_failure_rate) }}</dd></div>
            <div><dt>受影响答卷比例</dt><dd>{{ percent(detail.rates?.affected_ratio) }}</dd></div>
            <div><dt>请求 / 失败</dt><dd>{{ detail.save_stats?.requests ?? 0 }} / {{ detail.save_stats?.failed_requests ?? 0 }}</dd></div>
            <div><dt>条目 / 失败</dt><dd>{{ detail.save_stats?.items ?? 0 }} / {{ detail.save_stats?.failed_items ?? 0 }}</dd></div>
            <div><dt>按规则拒绝</dt><dd>{{ detail.save_stats?.expected_rejections ?? 0 }}</dd></div>
            <div><dt>异常事件：待处理 / 已恢复</dt><dd>{{ detail.save_stats?.events_pending ?? 0 }} / {{ detail.save_stats?.events_recovered ?? 0 }}</dd></div>
          </dl>
          <p class="ws-muted ea-meta">分母状态：{{ detail.rates?.denominator_status?.save_requests }} · 无分母时显示「无分母」而非 0。</p>
        </section>

        <section class="ea-card">
          <h2 class="ws-section-title">逐人核对（{{ detail.students?.length || 0 }}）</h2>
          <div class="ws-table-wrap" tabindex="0" role="region" aria-label="考生答卷核对">
            <table class="ws-table is-stackable">
              <thead>
                <tr>
                  <th scope="col">学生</th><th scope="col">状态</th><th scope="col">交卷原因</th>
                  <th scope="col">最后保存</th><th scope="col">最高答案版本</th>
                  <th scope="col">未恢复题目</th><th scope="col">成绩</th><th scope="col">超时待收</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="student in detail.students" :key="student.submission_id">
                  <td data-label="学生">{{ student.name }} <span class="ws-mono ws-muted">{{ student.student_no }}</span></td>
                  <td data-label="状态">{{ student.status }}</td>
                  <td data-label="交卷原因">{{ student.submission_reason || '—' }}</td>
                  <td data-label="最后保存">{{ stamp(student.last_saved_at) }}</td>
                  <td data-label="最高答案版本" class="is-numeric">{{ student.max_answer_version ?? '—' }}</td>
                  <td data-label="未恢复题目" class="is-numeric">{{ student.save_anomaly_questions }}</td>
                  <td data-label="成绩" class="is-numeric">{{ student.score ?? '—' }}</td>
                  <td data-label="超时待收">{{ student.pending ? '是' : '否' }}</td>
                </tr>
                <tr v-if="!detail.students?.length">
                  <td colspan="8" class="ws-muted ea-empty-cell">尚无开考记录。</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <section class="ea-card">
          <h2 class="ws-section-title">异常回执明细（脱敏）</h2>
          <div class="ws-table-wrap" tabindex="0" role="region" aria-label="保存异常回执">
            <table class="ws-table is-stackable">
              <thead>
                <tr>
                  <th scope="col">发生时间</th><th scope="col">请求编号</th><th scope="col">答卷</th>
                  <th scope="col">题目</th><th scope="col">入口</th><th scope="col">错误码</th>
                  <th scope="col">结果</th><th scope="col">恢复依据</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="event in detail.events" :key="event.id">
                  <td data-label="发生时间">{{ stamp(event.occurred_at) }}</td>
                  <td data-label="请求编号" class="ws-mono">{{ event.request_id }}</td>
                  <td data-label="答卷" class="is-numeric">{{ event.submission_id }}</td>
                  <td data-label="题目" class="is-numeric">{{ event.question_id ?? '整批' }}</td>
                  <td data-label="入口">{{ event.entry }}</td>
                  <td data-label="错误码">{{ event.error_code }}</td>
                  <td data-label="结果">
                    <span class="ws-badge" :class="event.outcome === 'recovered' ? 'is-primary' : (event.outcome === 'pending' ? 'is-warning' : '')">
                      {{ OUTCOME_LABELS[event.outcome] || event.outcome }}
                    </span>
                  </td>
                  <td data-label="恢复依据">{{ event.recovery_basis || '—' }}</td>
                </tr>
                <tr v-if="!detail.events?.length">
                  <td colspan="8" class="ws-muted ea-empty-cell">该场次暂无保存异常记录。</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
      </template>
    </div>
  </AppLayout>
</template>

<style scoped>
.ea-page { display: flex; flex-direction: column; gap: 16px; min-width: 0; }
.ea-head { display: flex; justify-content: space-between; gap: 12px; flex-wrap: wrap; align-items: flex-start; }
.ea-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.ea-stat-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; }
.ea-stat {
  display: flex; flex-direction: column; gap: 4px; padding: 14px 16px;
  border: 1px solid var(--ws-border); border-radius: var(--ws-radius-md, 6px);
  background: var(--ws-surface); min-width: 0;
}
.ea-stat strong { font-size: 24px; }
.ea-stat small { color: var(--ws-muted); font-size: 12px; }
.ea-card {
  background: var(--ws-surface); border: 1px solid var(--ws-border);
  border-radius: var(--ws-radius-md, 6px); padding: 16px;
  display: flex; flex-direction: column; gap: 10px; min-width: 0;
}
.ea-kv { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 8px; margin: 0; }
.ea-kv dt { font-size: 12px; color: var(--ws-muted); }
.ea-kv dd { margin: 2px 0 0; font-size: 14px; font-weight: 600; }
.ea-meta { margin: 0; font-size: 12px; }
.ea-state { padding: 24px; text-align: center; color: var(--ws-muted); }
.ea-empty-cell { text-align: center; padding: 16px; }
@media (max-width: 720px) {
  .ea-actions { width: 100%; }
}
</style>
