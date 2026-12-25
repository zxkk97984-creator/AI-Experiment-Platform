<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import TeacherSelect from '../../components/teacher/ui/TeacherSelect.vue'
import { statisticsAPI } from '../../api/statistics.js'
import { downloadBlob, errorMessage } from '../../api/accountManagement.js'
import { formatDateTime } from '../../utils/format.js'
import {
  STATISTICS_REASON_LABELS, STATISTICS_STATUS_LABELS, aggregateStatistics, buildStatisticsCsv, statisticsAvailability,
} from '../../utils/gradebook.js'

const router = useRouter()
const data = ref(null)
const loading = ref(true)
const failed = ref(false)
const error = ref('')
const exporting = ref(false)
const exportError = ref('')
const courseFilter = ref('all')
const termFilter = ref('all')
const offeringFilter = ref('all')
const statusFilter = ref('all')
const search = ref('')

function examClassLabel(exam) {
  const courseTitle = String(exam?.course_title || '').trim()
  const raw = String(exam?.class_name || exam?.offering_name || '').trim()
  if (!raw) return ''
  if (courseTitle && raw.startsWith(`${courseTitle} · `)) return raw.slice(courseTitle.length + 3).trim()
  return raw
}
function examOfferingKey(exam) {
  if (exam?.offering_id != null) return `offering:${exam.offering_id}`
  if (exam?.offering_code) return `code:${exam.offering_code}`
  const cls = examClassLabel(exam)
  if (cls) return `class:${cls}`
  return 'shared'
}

const exams = computed(() => (Array.isArray(data.value?.exams) ? data.value.exams : []))
const hasTermMetadata = computed(() => exams.value.some(exam => Boolean(exam.term_name)))
const hasOfferingMetadata = computed(() => exams.value.some(exam => Boolean(exam.offering_id != null || exam.offering_code || exam.class_name || exam.offering_name)))

const courseOptions = computed(() => {
  const courses = new Map()
  for (const exam of exams.value) {
    const key = String(exam.course_id ?? exam.course_title ?? 'unknown')
    if (!courses.has(key)) {
      courses.set(key, { value: key, title: exam.course_title || '未命名课程', code: exam.course_code || '', count: 0 })
    }
    courses.get(key).count += 1
  }
  return [
    { value: 'all', label: '全部课程', description: `权限内 ${exams.value.length} 场考试` },
    ...[...courses.values()].map(course => ({
      value: course.value,
      label: course.title,
      description: [course.code ? `课程 ${course.code}` : '', `${course.count} 场考试`].filter(Boolean).join(' · '),
    })),
  ]
})
const termOptions = computed(() => {
  const terms = new Map()
  for (const exam of exams.value) {
    if (!exam.term_name) continue
    const key = String(exam.term_id ?? exam.term_name)
    if (!terms.has(key)) terms.set(key, { value: key, label: exam.term_name, count: 0 })
    terms.get(key).count += 1
  }
  return [
    { value: 'all', label: '全部学期', description: `共 ${exams.value.length} 场考试` },
    ...[...terms.values()].map(term => ({ value: term.value, label: term.label, description: `${term.count} 场考试` })),
  ]
})
const offeringOptions = computed(() => {
  const scoped = exams.value.filter(exam => {
    if (courseFilter.value !== 'all' && String(exam.course_id ?? exam.course_title ?? 'unknown') !== courseFilter.value) return false
    if (termFilter.value !== 'all' && String(exam.term_id ?? exam.term_name ?? '') !== termFilter.value) return false
    return true
  })
  const map = new Map()
  for (const exam of scoped) {
    const key = examOfferingKey(exam)
    if (!map.has(key)) {
      const classLabel = examClassLabel(exam)
      const label = key === 'shared'
        ? '共享课程模板（未绑定教学班）'
        : [classLabel || `教学班 #${exam.offering_id}`, exam.offering_code].filter(Boolean).join(' · ')
      map.set(key, {
        value: key,
        label,
        courseTitle: exam.course_title || '',
        termName: exam.term_name || '',
        expectedCount: exam.expected_count ?? exam.eligible_count ?? null,
        count: 0,
      })
    }
    map.get(key).count += 1
  }
  return [
    { value: 'all', label: '全部教学班', description: `${scoped.length} 场考试` },
    ...[...map.values()].map(item => ({
      value: item.value,
      label: item.label,
      description: [
        item.courseTitle,
        item.termName,
        item.expectedCount != null ? `应考 ${item.expectedCount} 人` : '',
        `${item.count} 场考试`,
      ].filter(Boolean).join(' · '),
    })),
  ]
})
const statusOptions = computed(() => {
  const options = [{ value: 'all', label: '全部状态' }]
  const seen = new Set()
  for (const exam of exams.value) {
    const code = String(exam.status || 'unknown')
    if (seen.has(code)) continue
    seen.add(code)
    options.push({ value: code, label: STATISTICS_STATUS_LABELS[code] || code })
  }
  return options
})
const filteredExams = computed(() => {
  const keyword = search.value.trim().toLocaleLowerCase()
  return exams.value.filter(exam => {
    if (courseFilter.value !== 'all' && String(exam.course_id ?? exam.course_title ?? 'unknown') !== courseFilter.value) return false
    if (termFilter.value !== 'all' && String(exam.term_id ?? exam.term_name ?? '') !== termFilter.value) return false
    if (offeringFilter.value !== 'all' && examOfferingKey(exam) !== offeringFilter.value) return false
    if (statusFilter.value !== 'all' && String(exam.status || 'unknown') !== statusFilter.value) return false
    if (keyword) {
      const haystack = [
        exam.title,
        exam.course_title,
        exam.course_code,
        exam.term_name,
        exam.class_name,
        exam.offering_name,
        exam.offering_code,
        exam.offering_id != null ? String(exam.offering_id) : '',
      ].filter(Boolean).join(' ').toLocaleLowerCase()
      if (!haystack.includes(keyword)) return false
    }
    return true
  })
})
const hasActiveFilters = computed(() => (
  courseFilter.value !== 'all'
  || termFilter.value !== 'all'
  || offeringFilter.value !== 'all'
  || statusFilter.value !== 'all'
  || Boolean(search.value.trim())
))
const hasServerSummary = computed(() => Boolean(data.value) && (
  data.value.average_percentage !== undefined || data.value.pass_rate !== undefined
  || data.value.classified_count !== undefined || data.value.valid_count !== undefined || data.value.calculable !== undefined
))
const serverOverview = computed(() => statisticsAvailability(data.value || {}))
const filteredOverview = computed(() => aggregateStatistics(filteredExams.value))
const overview = computed(() => {
  if (!data.value) return null
  if (!hasActiveFilters.value && hasServerSummary.value) {
    const view = serverOverview.value
    return {
      gradedCount: Number(data.value.graded_count ?? view.gradedCount),
      validCount: view.validCount,
      missingCount: view.missingCount,
      passCount: view.passCount,
      computable: view.computable,
      averageText: view.computable && view.averageValue !== null ? view.averageValue.toFixed(1) : '暂不可算',
      passRateText: view.computable && view.passRateValue !== null ? `${view.passRateValue}%` : '暂不可算',
      reason: view.reason,
      reasonLabel: view.reasonLabel,
      zeroPass: view.zeroPass,
    }
  }
  const agg = filteredOverview.value
  return {
    ...agg,
    averageText: agg.computable && agg.averageValue !== null ? agg.averageValue.toFixed(1) : '暂不可算',
    passRateText: agg.computable && agg.passRateValue !== null ? `${agg.passRateValue}%` : '暂不可算',
    reasonLabel: agg.reason ? (STATISTICS_REASON_LABELS[agg.reason] || '暂不可统计') : '',
  }
})
const warnings = computed(() => {
  if (!data.value || !overview.value) return []
  const view = overview.value
  const lines = []
  if (!view.computable) {
    if (view.gradedCount === 0) {
      lines.push('尚无评分：已评分 0 份，暂无可统计样本，百分制均分与及格率暂不可算。')
    } else if (view.missingCount > 0 && view.validCount === 0) {
      lines.push(`${view.missingCount} 份已评分成绩缺少有效原始满分，暂未计入百分制均分与及格率。原始得分已保留，不会按当前试题分值回填。`)
    } else {
      lines.push(`${view.gradedCount} 份已评分成绩暂无可统计的原始分或满分基线，暂未计入百分制均分与及格率。原始得分已保留。`)
    }
  } else if (view.missingCount > 0) {
    lines.push(`${view.missingCount} 份已评分成绩缺少有效满分基线，未计入百分制均分与及格率；有效样本 ${view.validCount} 份。原始得分已保留。`)
  }
  return lines
})
const missingNote = computed(() => {
  const view = overview.value
  if (!view || !view.computable || !view.missingCount) return ''
  return `有效样本 ${view.validCount} 份，另有 ${view.missingCount} 份缺满分未计入比率；及格 ${view.passCount}/${view.validCount} 人。`
})
const rows = computed(() => filteredExams.value.map(exam => ({
  ...exam,
  classLabel: examClassLabel(exam),
  view: statisticsAvailability(exam),
})))
const exportScopeText = computed(() => {
  const parts = []
  if (courseFilter.value !== 'all') {
    parts.push(courseOptions.value.find(option => option.value === courseFilter.value)?.label || '所选课程')
  }
  if (termFilter.value !== 'all') {
    parts.push(termOptions.value.find(option => option.value === termFilter.value)?.label || '所选学期')
  }
  if (offeringFilter.value !== 'all') {
    parts.push(offeringOptions.value.find(option => option.value === offeringFilter.value)?.label || '所选教学班')
  }
  return parts.length ? parts.join('-') : '全部课程'
})

watch([courseFilter, termFilter], () => {
  if (offeringFilter.value !== 'all' && !offeringOptions.value.some(option => option.value === offeringFilter.value)) {
    offeringFilter.value = 'all'
  }
})

async function load() {
  loading.value = true
  failed.value = false
  error.value = ''
  try {
    const res = await statisticsAPI.teacherGrades()
    data.value = res.data
    if (courseFilter.value !== 'all' && !courseOptions.value.some(option => option.value === courseFilter.value)) courseFilter.value = 'all'
    if (termFilter.value !== 'all' && !termOptions.value.some(option => option.value === termFilter.value)) termFilter.value = 'all'
    if (offeringFilter.value !== 'all' && !offeringOptions.value.some(option => option.value === offeringFilter.value)) offeringFilter.value = 'all'
    if (statusFilter.value !== 'all' && !statusOptions.value.some(option => option.value === statusFilter.value)) statusFilter.value = 'all'
  } catch (e) {
    failed.value = true
    data.value = null
    error.value = errorMessage(e) || '加载成绩统计失败'
  } finally {
    loading.value = false
  }
}
function statusLabel(status) {
  return STATISTICS_STATUS_LABELS[status] || status || '未知状态'
}
function clearFilters() {
  courseFilter.value = 'all'
  termFilter.value = 'all'
  offeringFilter.value = 'all'
  statusFilter.value = 'all'
  search.value = ''
}
function examMetaText(row) {
  return [
    row.course_title,
    row.term_name,
    row.classLabel || (!row.offering_id && hasOfferingMetadata.value ? '共享课程模板' : ''),
    statusLabel(row.status),
  ].filter(Boolean).join(' · ')
}
function goExam(exam) {
  if (exam.route) router.push(exam.route)
  else router.push(`/teacher/exams/${exam.id}/grades`)
}
function exportCsv() {
  if (exporting.value || !filteredExams.value.length) return
  exporting.value = true
  exportError.value = ''
  try {
    // UTF-8 BOM 便于 Excel 直接识别中文；空值/不可计算项不会写成 0。
    const csv = `\ufeff${buildStatisticsCsv(filteredExams.value)}`
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' })
    downloadBlob(blob, `考试成绩统计-${exportScopeText.value}.csv`)
  } catch (e) {
    exportError.value = e?.message || '导出统计失败，请重试。'
  } finally {
    exporting.value = false
  }
}

onMounted(load)
</script>

<template>
  <AppLayout content-mode="list">
    <section class="stats-page ta-page gb-stats">
      <header class="ta-page-head gb-stats-head">
        <div>
          <h1 class="ta-page-title">考试成绩统计</h1>
          <p class="ta-page-sub">按有效原始满分折算百分制成绩。仅汇总当前教师有权限查看的课程与考试。</p>
        </div>
        <div class="ta-page-actions gb-stats-actions">
          <div class="gb-stats-course">
            <TeacherSelect v-model="courseFilter" :options="courseOptions" aria-label="按课程筛选" placeholder="全部课程" />
          </div>
          <button type="button" class="ta-btn gb-stats-export" :disabled="exporting || !filteredExams.length" @click="exportCsv">
            <AppIcon name="download" :size="14" /><span>{{ exporting ? '正在导出…' : '导出统计 CSV' }}</span>
          </button>
        </div>
      </header>

      <p v-if="exportError" class="ta-alert is-danger" role="alert">{{ exportError }}</p>

      <section v-if="loading && !data" class="ta-panel gb-stats-state" role="status">
        <AppIcon name="refresh" :size="18" />
        <div><strong>正在加载成绩统计…</strong><p class="ta-help">正在汇总权限内的课程与考试场次。</p></div>
      </section>
      <section v-else-if="!data" class="ta-panel gb-stats-state" role="alert">
        <AppIcon name="warning" :size="18" />
        <div>
          <strong>成绩统计加载失败</strong>
          <p class="ta-help">{{ error || '请稍后重试。' }}</p>
          <button type="button" class="ta-btn ta-btn-sm" @click="load">重试</button>
        </div>
      </section>

      <template v-else>
        <section class="gb-stats-overview" aria-label="成绩总览">
          <p class="gb-stats-summary">
            <span>已评分 <strong>{{ overview.gradedCount }}</strong> 份</span>
            <span>有效样本 <strong>{{ overview.validCount }}</strong> 份</span>
            <span>均分 <strong class="gb-stats-overall-avg">{{ overview.computable ? overview.averageText : '暂不可算' }}</strong></span>
            <span>及格率 <strong class="gb-stats-overall-pass">{{ overview.computable ? overview.passRateText : '暂不可算' }}</strong></span>
            <span v-if="overview.computable && overview.missingCount" class="gb-stats-partial">缺满分 {{ overview.missingCount }} 份未计入比率</span>
          </p>
          <p v-if="missingNote" class="ta-help gb-stats-missing-note">{{ missingNote }}</p>
          <p v-else-if="!overview.computable" class="ta-help gb-stats-missing-note">
            {{ overview.gradedCount === 0 ? '尚无评分：暂无可统计样本。' : `${overview.reasonLabel || '暂不可统计'}：${overview.missingCount || overview.gradedCount} 份成绩未纳入比率，原始得分已保留。` }}
          </p>
        </section>

        <p v-for="(line, index) in warnings" :key="index" class="ta-alert is-warning gb-stats-warning" role="status">{{ line }}</p>

        <div v-if="exams.length" class="gb-stats-toolbar">
          <div v-if="hasTermMetadata" class="gb-stats-filter gb-stats-term">
            <TeacherSelect v-model="termFilter" :options="termOptions" aria-label="按学期筛选" placeholder="全部学期" />
          </div>
          <div v-if="hasOfferingMetadata" class="gb-stats-filter gb-stats-offering">
            <TeacherSelect v-model="offeringFilter" :options="offeringOptions" aria-label="按教学班筛选" placeholder="全部教学班" filterable />
          </div>
          <div class="gb-stats-filter">
            <TeacherSelect v-model="statusFilter" :options="statusOptions" aria-label="按考试状态筛选" placeholder="全部状态" />
          </div>
          <div class="searchbox gb-stats-search">
            <AppIcon name="search" :size="15" />
            <input v-model="search" class="ta-input" type="search" placeholder="搜索考试名称、学期或教学班编码" aria-label="搜索考试名称" />
          </div>
          <button v-if="hasActiveFilters" type="button" class="ta-link gb-stats-clear" @click="clearFilters">清除筛选</button>
          <span class="gb-stats-count">共 {{ filteredExams.length }} / {{ exams.length }} 场</span>
        </div>

        <div v-if="!exams.length" class="ta-panel ta-empty gb-stats-empty">
          <AppIcon name="exam" :size="22" />
          <strong>暂无考试</strong>
          <p>创建并发布考试、完成评分后，成绩会汇总到这里。</p>
        </div>
        <div v-else-if="!filteredExams.length" class="ta-panel ta-empty gb-stats-empty">
          <strong>没有符合筛选条件的考试</strong>
          <p>当前权限范围内没有匹配的场次；清除筛选后再试。</p>
          <button type="button" class="ta-btn ta-btn-sm" @click="clearFilters">清除筛选</button>
        </div>
        <div v-else class="gb-stats-table-wrap">
          <table class="gb-stats-table ta-table">
            <caption class="sr-only">跨课程考试成绩统计</caption>
            <thead>
              <tr>
                <th scope="col" class="gb-stats-th-exam">场次</th>
                <th scope="col" class="is-num">应考</th>
                <th scope="col" class="is-num">已评分</th>
                <th scope="col" class="is-num">有效成绩</th>
                <th scope="col" class="is-num">百分制均分</th>
                <th scope="col" class="is-num">及格率</th>
                <th scope="col" class="is-actions">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in rows" :key="row.id">
                <td class="gb-stats-exam" data-label="场次">
                  <div class="gb-stats-exam-head">
                    <button type="button" class="gb-stats-exam-link" @click="goExam(row)">{{ row.title || '未命名考试' }}</button>
                    <span v-if="row.offering_code" class="gb-stats-code">{{ row.offering_code }}</span>
                  </div>
                  <small class="gb-stats-exam-meta">{{ examMetaText(row) }}</small>
                </td>
                <td class="is-num" data-label="应考">{{ row.expected_count ?? row.eligible_count ?? '—' }}</td>
                <td class="is-num" data-label="已评分">{{ row.view.gradedCount }}</td>
                <td class="is-num" data-label="有效成绩">{{ row.view.validCount }}</td>
                <td class="is-num gb-stats-avg" :class="{ 'is-missing': row.view.averageValue === null }" data-label="百分制均分">{{ row.view.averageCellText }}</td>
                <td class="is-num gb-stats-pass" :class="{ 'is-missing': row.view.passRateValue === null }" data-label="及格率">{{ row.view.passRateText }}</td>
                <td class="is-actions" data-label="操作">
                  <button type="button" class="ta-link gb-stats-open" @click="goExam(row)">{{ row.view.gradedCount > 0 || row.view.validCount > 0 ? '查看明细' : '查看名单' }}</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <section class="gb-stats-basis" aria-labelledby="gb-stats-basis-title">
          <h2 id="gb-stats-basis-title">统计依据</h2>
          <p>只有满分有效且已完成评分的答卷才纳入百分制均分与及格率；缺满分或满分未知的历史成绩保留原始得分，但暂不计入这些比率，也不会按当前试题分值回填。</p>
          <p>有有效答卷且无人及格时，及格率才显示 0%；尚无评分或缺满分基线时显示「暂不可算」，不显示假 0% 或失败圆环。导出与页面使用同一口径，不把空值写成 0。</p>
          <p v-if="overview.reason && !overview.computable" class="ta-help">当前不可计算原因：{{ overview.reasonLabel || STATISTICS_REASON_LABELS[overview.reason] || overview.reason }}。</p>
          <p v-if="data.as_of" class="ta-help">统计快照时间：{{ formatDateTime(data.as_of, { seconds: true }) }}（全部场次使用同一快照时刻，刷新页面后重新读取）。</p>
        </section>
      </template>
    </section>
  </AppLayout>
</template>

<style scoped>
.gb-stats { display: grid; gap: 16px; min-width: 0; color: var(--ta-ink, #222a29); }
.gb-stats-head { margin-bottom: 0; }
.gb-stats-actions { align-items: center; gap: 10px; }
.gb-stats-course { width: 190px; max-width: 100%; }
.gb-stats-course :deep(.ta-input) { min-height: 37px; padding: 6px 11px; font-size: 14px; }
.gb-stats-state { display: flex; align-items: flex-start; gap: 12px; padding: 22px 18px; border: 1px solid var(--ta-line, #e1e4df); }
.gb-stats-state > .app-icon { color: var(--ta-green, #136548); flex: none; margin-top: 2px; }
.gb-stats-state strong { display: block; font-size: 15px; }
.gb-stats-state .ta-help { margin-top: 3px; }
.gb-stats-state .ta-btn { margin-top: 8px; }

.gb-stats-overview { display: grid; gap: 4px; padding: 12px 0 14px; border-top: 1px solid var(--ta-line-strong, #cfd5cf); border-bottom: 1px solid var(--ta-line, #e1e4df); }
.gb-stats-summary { display: flex; align-items: baseline; gap: 6px 22px; flex-wrap: wrap; margin: 0; color: #37433f; font-size: 14px; }
.gb-stats-summary strong { margin-left: 4px; font-family: var(--ta-mono, Consolas, monospace); font-size: 15px; font-weight: 600; color: #202827; font-variant-numeric: tabular-nums; }
.gb-stats-summary .gb-stats-overall-avg, .gb-stats-summary .gb-stats-overall-pass { font-family: var(--ta-body-font, "Microsoft YaHei", sans-serif); font-size: 15px; }
.gb-stats-summary .gb-stats-partial { color: var(--ta-warn, #9a5a16); font-size: 12.5px; }
.gb-stats-missing-note { margin-top: 2px; }
.gb-stats-warning { margin: 0; padding: 13px 16px; border-left: 3px solid #b67b25; border-radius: 0; background: var(--ta-warm, #fff6df); color: #694817; font-size: 13px; line-height: 1.65; }

.gb-stats-toolbar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; padding-top: 2px; }
.gb-stats-filter { width: 170px; max-width: 100%; }
.gb-stats-term { width: 210px; }
.gb-stats-offering { width: 230px; }
.gb-stats-filter :deep(.ta-input) { min-height: 38px; padding: 7px 11px; font-size: 13px; }
.gb-stats-search { position: relative; display: flex; align-items: center; margin-left: auto; flex: 0 1 260px; min-width: 170px; }
.gb-stats-search > .app-icon { position: absolute; left: 11px; color: var(--ta-muted, #66706c); pointer-events: none; }
.gb-stats-search .ta-input { min-height: 38px; padding: 7px 12px 7px 33px; font-size: 13px; }
.gb-stats-clear { font-size: 13px; }
.gb-stats-count { color: var(--ta-muted, #66706c); font-family: var(--ta-mono, Consolas, monospace); font-size: 12px; white-space: nowrap; }

.gb-stats-table-wrap { width: 100%; overflow-x: auto; border-top: 1px solid var(--ta-line-strong, #cfd5cf); }
.gb-stats-table { width: 100%; min-width: 680px; border-collapse: collapse; font-size: 14px; }
.gb-stats-table th { height: 42px; padding: 0 14px; border-bottom: 1px solid var(--ta-line-strong, #cfd5cf); background: #f6f6f2; color: #37433f; font-size: 13px; font-weight: 500; text-align: left; white-space: nowrap; }
.gb-stats-table td { height: 54px; padding: 8px 14px; border-bottom: 1px solid var(--ta-line, #e1e4df); vertical-align: middle; color: #202827; }
.gb-stats-table tbody tr:hover td { background: #fafaf7; }
.gb-stats-table .is-num { text-align: right; font-family: var(--ta-mono, Consolas, monospace); font-variant-numeric: tabular-nums; white-space: nowrap; }
.gb-stats-table .is-actions { text-align: right; white-space: nowrap; }
.gb-stats-table th.is-num, .gb-stats-table th.is-actions { font-family: var(--ta-body-font, "Microsoft YaHei", sans-serif); }
.gb-stats-exam { min-width: 240px; }
.gb-stats-exam-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px 8px; }
.gb-stats-exam-link { padding: 0; border: 0; background: transparent; color: #202827; font-size: 14.5px; font-weight: 600; text-align: left; }
.gb-stats-exam-link:hover { color: var(--ta-green, #136548); text-decoration: underline; }
.gb-stats-code { display: inline-block; padding: 1px 6px; border-radius: 3px; background: #eef2ee; color: #355046; font-family: var(--ta-mono, Consolas, monospace); font-size: 11.5px; font-weight: 500; white-space: nowrap; }
.gb-stats-exam-meta { display: block; margin-top: 3px; color: var(--ta-muted, #66706c); font-size: 12px; line-height: 1.5; }
.gb-stats-table .is-missing { color: var(--ta-muted, #66706c); font-family: var(--ta-body-font, "Microsoft YaHei", sans-serif); font-size: 13px; }
.gb-stats-open { font-size: 13px; white-space: nowrap; }

.gb-stats-basis { display: grid; gap: 6px; padding-top: 16px; border-top: 1px solid var(--ta-line-strong, #cfd5cf); }
.gb-stats-basis h2 { margin: 0; font-size: 15px; font-weight: 600; color: #202827; }
.gb-stats-basis p { margin: 0; color: #37433f; font-size: 13px; line-height: 1.75; }
.gb-stats-basis .ta-help { color: var(--ta-muted, #66706c); font-size: 12.5px; }

@media (max-width: 720px) {
  .gb-stats-actions { justify-content: flex-start; width: 100%; }
  .gb-stats-course { flex: 1 1 160px; }
  .gb-stats-search { margin-left: 0; flex: 1 1 100%; }
  .gb-stats-filter { flex: 1 1 140px; width: auto; }
  .gb-stats-table { min-width: 0; }
  .gb-stats-table thead { display: none; }
  .gb-stats-table, .gb-stats-table tbody { display: block; width: 100%; }
  .gb-stats-table tbody tr { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px 14px; padding: 14px 2px; border-bottom: 1px solid var(--ta-line, #e1e4df); }
  .gb-stats-table td { display: block; height: auto; padding: 0; border: 0; text-align: left; white-space: normal; }
  .gb-stats-table .is-num, .gb-stats-table .is-actions { text-align: left; }
  .gb-stats-table td::before { content: attr(data-label); display: block; margin-bottom: 3px; color: var(--ta-muted, #66706c); font-family: var(--ta-body-font, "Microsoft YaHei", sans-serif); font-size: 12px; font-weight: 500; }
  .gb-stats-table td.gb-stats-exam { grid-column: 1 / -1; }
  .gb-stats-table td.gb-stats-exam::before { display: none; }
  .gb-stats-table td.is-actions { grid-column: 1 / -1; }
}
</style>
