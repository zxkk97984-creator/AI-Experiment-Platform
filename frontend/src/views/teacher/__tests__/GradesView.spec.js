/**
 * E06/E07/E09 单场成绩：统一口径统计与无样本空态、服务端分页筛选与 URL 恢复、防抖/IME 搜索、
 * 导出完整性、最近请求保护、强交单层确认（默认取消/重读状态/busy/失败保留原因）、延时、讲评抽屉。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { nextTick } from 'vue'

const toast = vi.hoisted(() => vi.fn())
const pushMock = vi.hoisted(() => vi.fn())
const replaceMock = vi.hoisted(() => vi.fn())
const getGradesMock = vi.hoisted(() => vi.fn())
const forceSubmitMock = vi.hoisted(() => vi.fn())
const extendSubmissionMock = vi.hoisted(() => vi.fn())
const releaseReviewMock = vi.hoisted(() => vi.fn())
const updateExamMock = vi.hoisted(() => vi.fn())
const navigation = vi.hoisted(() => ({ route: { path: '/teacher/exams/5/grades', params: { id: '5' }, query: {} } }))

vi.mock('vue-router', () => ({
  useRoute: () => navigation.route,
  useRouter: () => ({ push: pushMock, replace: replaceMock }),
  createRouter: () => ({ beforeEach: vi.fn(), afterEach: vi.fn(), currentRoute: { value: {} }, push: vi.fn() }),
  createWebHistory: () => ({}),
}))
vi.mock('../../../api/exams.js', () => ({
  examsAPI: {
    getGrades: getGradesMock, forceSubmit: forceSubmitMock, extendSubmission: extendSubmissionMock,
    releaseReview: releaseReviewMock, update: updateExamMock,
  },
}))
vi.mock('../../../stores/app.js', () => ({ useAppStore: () => ({ showToast: toast }) }))

import GradesView from '../GradesView.vue'

enableAutoUnmount(afterEach)

function defaultItems() {
  return [
    { id: 1, submission_id: 7, student_id: 1, student_name: '林书瑶', student_number: '2026001', status: 'graded', score: 10, last_saved_at: '2026-12-17T12:56:19Z', submitted_at: '2026-12-17T12:56:27Z', percentage: 100 },
    { id: 'absent-2', submission_id: 12, student_id: 2, student_name: '周子涵', student_number: '2026002', status: 'in_progress', expires_at: '2026-12-17T12:58:00Z', last_saved_at: '2026-12-17T12:56:35Z' },
    { id: 'absent-3', submission_id: null, student_id: 3, student_name: '王雨桐', student_number: '2026003', status: 'ready' },
  ]
}
function baseSummary(overrides = {}) {
  return {
    eligible_count: 3, expected_count: 3, total_people_count: 3, not_entered_count: 1, scheduled_count: 0, ready_count: 1,
    in_progress_count: 1, submitted_total: 1, submitted_breakdown: { submitted: 0, grading: 0, review_required: 0, graded: 1 },
    graded_count: 1, missed_count: 0, out_of_roster_count: 0,
    classified_count: 1, valid_count: 1, unclassified_count: 0, missing_baseline_count: 0,
    calculable: true, average_percentage: 100, average_score: 10, average_score_calculable: true,
    pass_rate: 100, excellent_rate: 100, pass_count: 1, excellent_count: 1, highest_score: 10,
    reason: null, reasons: [], warnings: [],
    status_counts: { scheduled: 0, ready: 1, in_progress: 1, submitted: 0, grading: 0, review_required: 0, graded: 1, missed: 0 },
    ...overrides,
  }
}
function baseData({ exam = {}, summary = {}, items, distribution, total, rest = {} } = {}) {
  const list = items ?? defaultItems()
  return { data: {
    exam: {
      title: '随堂测验 · 函数与列表', course_title: 'Python 与 AI 实验全流程', total_score: 10, status: 'published',
      start_at: '2026-12-17T12:00:00Z', end_at: '2026-12-17T13:00:00Z', server_now: '2026-12-17T12:56:42Z',
      show_score_after_grading: false, show_questions_after_review: false, show_answers_after_review: false, review_released_at: null,
      ...exam,
    },
    summary: baseSummary(summary),
    distribution: distribution ?? [{ label: '90–100', count: 1 }, { label: '80–89', count: 0 }, { label: '70–79', count: 0 }, { label: '60–69', count: 0 }, { label: '0–59', count: 0 }],
    items: list, total: total ?? list.length, page: 1, page_size: 10, ...rest,
  } }
}
function gradePage(page, total, overrides = {}) {
  const pageSize = 100
  const offset = (page - 1) * pageSize
  const items = Array.from({ length: Math.max(0, Math.min(pageSize, total - offset)) }, (_, index) => {
    const id = offset + index + 1
    return { id, submission_id: id, student_id: id, student_name: (overrides.prefix || '学生') + id, student_number: String(id), status: 'graded', score: 80, submitted_at: '2026-12-17T12:00:00Z' }
  })
  return { data: { exam: { title: '大班考试', total_score: 100, server_now: '2026-12-17T12:56:42Z' }, items, total, page, page_size: pageSize } }
}
function mountView() {
  return mount(GradesView, { attachTo: document.body, global: { stubs: { AppLayout: { template: '<div><slot /></div>' }, Teleport: true } } })
}
function rowByText(wrapper, text) {
  return wrapper.findAll('.grade-table tbody tr').find(row => row.text().includes(text))
}
async function clickTab(wrapper, label) {
  const tab = wrapper.findAll('.grade-tabs .exam-tab').find(node => node.text().startsWith(label))
  expect(tab, `页签 ${label}`).toBeTruthy()
  tab.element.click()
  await flushPromises()
}
async function search(wrapper, value, { enter = true } = {}) {
  const input = wrapper.get('input[aria-label="搜索学生姓名或学号"]')
  await input.setValue(value)
  if (enter) await input.trigger('keydown', { key: 'Enter' })
  await flushPromises()
}
async function openPolicy(wrapper) {
  const button = wrapper.findAll('button').find(node => node.text() === '讲评与公开')
  await button.trigger('click')
  await nextTick()
}

describe('单场成绩 GradesView（E06/E07/E09）', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.useRealTimers()
    navigation.route = { path: '/teacher/exams/5/grades', params: { id: '5' }, query: {} }
    getGradesMock.mockResolvedValue(baseData())
    forceSubmitMock.mockResolvedValue({ data: { id: 12, status: 'submitted' } })
    extendSubmissionMock.mockResolvedValue({ data: { id: 12 } })
    releaseReviewMock.mockResolvedValue({ data: { id: 5, review_released_at: '2026-12-17T13:10:00Z' } })
    vi.stubGlobal('URL', class extends URL {
      static createObjectURL = vi.fn(() => 'blob:test')
      static revokeObjectURL = vi.fn()
    })
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  })
  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
    document.body.innerHTML = ''
    document.body.style.overflow = ''
  })

  it('A01 成绩页：标题/应考已交已评/均分及格率/有效样本、分列行与操作；未入场折叠可入场并可按页签筛选', async () => {
    const wrapper = mountView()
    await flushPromises()
    expect(getGradesMock).toHaveBeenCalledWith('5', { page: 1, page_size: 10, sort: 'score_desc' })
    expect(wrapper.get('h1').text()).toBe('随堂测验 · 函数与列表 · 成绩')
    expect(wrapper.get('.exam-crumbs').text()).toContain('Python 与 AI 实验全流程')
    const stats = wrapper.get('.grade-stats').text()
    expect(stats).toContain('应考')
    expect(stats).toContain('已交卷')
    expect(stats).toContain('已评分')
    expect(stats).toContain('百分制均分')
    expect(stats).toContain('100')
    expect(stats).toContain('及格率')
    expect(stats).toContain('有效样本 1 人，满分 10 分')
    expect(wrapper.findAll('.grade-tabs .exam-tab').map(node => node.text().replace(/\s+/g, ' '))).toEqual(['全部 3', '未入场 1', '作答中 1', '已交卷 1', '待复核 0'])
    const rows = wrapper.findAll('.grade-table tbody tr')
    expect(rows).toHaveLength(3)
    expect(rows[0].text()).toContain('林书瑶')
    expect(rows[0].text()).toContain('2026001')
    expect(rows[0].text()).toContain('已评分')
    expect(rows[0].text()).toContain('10 / 10')
    expect(rows[0].text()).toContain('100')
    expect(rows[0].text()).toContain('查看答卷')
    expect(rows[1].text()).toContain('作答中')
    expect(rows[1].text()).toContain('20:56:35')
    expect(rows[1].text()).toContain('剩余 1:18')
    expect(rows[1].text()).toContain('延时')
    expect(rows[1].text()).toContain('强制交卷')
    expect(rows[2].text()).toContain('未入场')
    expect(rows[2].text()).toContain('可入场')
    expect(rows[2].text()).toContain('未交卷')

    // 顶部数字卡同页筛选
    const submittedStat = wrapper.findAll('.stat-button').find(node => node.text().includes('已交卷'))
    submittedStat.element.click()
    await flushPromises()
    expect(getGradesMock).toHaveBeenLastCalledWith('5', { page: 1, page_size: 10, sort: 'score_desc', status: 'submitted_total' })
    expect(replaceMock).toHaveBeenLastCalledWith(expect.objectContaining({ query: expect.objectContaining({ status: 'submitted_total' }) }))

    // 页签：未入场 → not_entered；细分下拉选择已评分 → 走服务端且「已交卷」组高亮
    await clickTab(wrapper, '未入场')
    expect(getGradesMock).toHaveBeenLastCalledWith('5', { page: 1, page_size: 10, sort: 'score_desc', status: 'not_entered' })
    await wrapper.get('select[aria-label="状态筛选"]').setValue('graded')
    await flushPromises()
    expect(getGradesMock).toHaveBeenLastCalledWith('5', { page: 1, page_size: 10, sort: 'score_desc', status: 'graded' })
    expect(wrapper.get('.grade-tabs .exam-tab.is-active').text()).toContain('已交卷')

    // 查看答卷跳转
    await rows[0].findAll('button').find(node => node.text() === '查看答卷').trigger('click')
    expect(pushMock).toHaveBeenLastCalledWith('/teacher/exams/5/grades/7')
    wrapper.unmount()
  })

  it('从 URL 恢复筛选/搜索/排序/分页，并在变更时写回 URL', async () => {
    navigation.route = {
      path: '/teacher/exams/5/grades', params: { id: '5' },
      query: { status: 'graded', score: 'excellent', sort: 'name', q: '目标', page: '2', size: '20' },
    }
    getGradesMock.mockResolvedValue(baseData({ total: 25 }))
    const wrapper = mountView()
    await flushPromises()
    expect(getGradesMock).toHaveBeenCalledWith('5', { page: 2, page_size: 20, sort: 'name', q: '目标', status: 'graded', score: 'excellent' })
    expect(wrapper.get('input[aria-label="搜索学生姓名或学号"]').element.value).toBe('目标')
    expect(wrapper.get('select[aria-label="状态筛选"]').element.value).toBe('graded')
    expect(wrapper.get('select[aria-label="百分制分段"]').element.value).toBe('excellent')
    expect(wrapper.get('select[aria-label="排序"]').element.value).toBe('name')
    await wrapper.get('select[aria-label="百分制分段"]').setValue('all')
    await flushPromises()
    expect(getGradesMock).toHaveBeenLastCalledWith('5', { page: 1, page_size: 20, sort: 'name', q: '目标', status: 'graded' })
    expect(replaceMock).toHaveBeenLastCalledWith(expect.objectContaining({ query: expect.objectContaining({ status: 'graded', sort: 'name', q: '目标', size: '20' }) }))
    expect(replaceMock.mock.calls.at(-1)[0].query).not.toHaveProperty('score')
    expect(replaceMock.mock.calls.at(-1)[0].query).not.toHaveProperty('page')
    wrapper.unmount()
  })

  it('有有效样本时：按分类人数显示及格率/优秀率并说明排除的缺满分样本，不使用当前题分回填', async () => {
    getGradesMock.mockResolvedValue(baseData({
      exam: { total_score: 100 },
      summary: {
        eligible_count: 10, expected_count: 10, total_people_count: 10, submitted_total: 8, graded_count: 8,
        classified_count: 3, unclassified_count: 5, missing_baseline_count: 5, valid_count: 3, calculable: true,
        average_percentage: 80, average_score: 120, average_score_calculable: true, pass_rate: 66.7, excellent_rate: 0,
        pass_count: 2, excellent_count: 0, highest_score: 120, reason: null, reasons: [], warnings: ['partial_missing_score_baseline'],
      },
      distribution: [{ label: '90–100', count: 1 }, { label: '80–89', count: 1 }, { label: '70–79', count: 1 }, { label: '60–69', count: 0 }, { label: '0–59', count: 0 }, { label: '满分未知', count: 5 }],
      items: [],
    }))
    const wrapper = mountView()
    await flushPromises()
    const metric = wrapper.findAll('.stat-item').find(card => card.text().includes('百分制均分'))
    expect(metric.text()).toContain('80')
    expect(wrapper.findAll('.stat-item').find(card => card.text().includes('及格率')).text()).toContain('66.7%')
    expect(wrapper.text()).toContain('及格 2/3，另 5 份缺满分')
    expect(wrapper.find('[data-testid="stat-not-calculable"]').exists()).toBe(false)
    expect(wrapper.find('.donut').exists()).toBe(true)
    expect(wrapper.find('.performance-stats').text()).toContain('及格 2/3 人')
    expect(wrapper.find('.performance-stats').text()).toContain('未及格 1 人')
    expect(wrapper.find('.performance-stats').text()).toContain('另 5 份缺满分')
    expect(wrapper.findAll('.bar-column').length).toBe(5)
    expect(wrapper.find('.bar-chart').text()).not.toContain('满分未知')
    expect(wrapper.get('.chart-note').text()).toContain('另有 5 份答卷缺少评分满分基线，未计入分布')
    expect(wrapper.find('.chart-empty').exists()).toBe(false)
    wrapper.unmount()
  })

  it('真实零分且满分有效：显示 0% 与 0 分均分并参与统计，不误判为无样本', async () => {
    getGradesMock.mockResolvedValue(baseData({
      summary: {
        graded_count: 1, classified_count: 1, valid_count: 1, unclassified_count: 0, missing_baseline_count: 0,
        calculable: true, average_percentage: 0, average_score: 0, average_score_calculable: true,
        pass_rate: 0, excellent_rate: 0, pass_count: 0, excellent_count: 0, highest_score: 0, reason: null, reasons: [], warnings: [],
      },
      distribution: [{ label: '90–100', count: 0 }, { label: '80–89', count: 0 }, { label: '70–79', count: 0 }, { label: '60–69', count: 0 }, { label: '0–59', count: 1 }],
    }))
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.findAll('.stat-item').find(card => card.text().includes('百分制均分')).text()).toContain('0')
    expect(wrapper.findAll('.stat-item').find(card => card.text().includes('及格率')).text()).toContain('0%')
    expect(wrapper.find('[data-testid="stat-not-calculable"]').exists()).toBe(false)
    expect(wrapper.find('.donut').attributes('aria-label')).toBe('及格率 0%')
    expect(wrapper.find('.performance-stats').text()).toContain('及格 0/1 人')
    expect(wrapper.find('.performance-stats').text()).toContain('未及格 1 人')
    expect(wrapper.findAll('.bar-column').some(node => node.text().includes('0–59') && node.text().includes('1'))).toBe(true)
    wrapper.unmount()
  })

  it.each([
    {
      name: '尚无已评分答卷（新字段 calculable=false, reason=no_graded_attempts）',
      summary: { graded_count: 0, classified_count: 0, valid_count: 0, missing_baseline_count: 0, unclassified_count: 0, calculable: false, average_percentage: null, average_score: null, average_score_calculable: false, pass_rate: null, excellent_rate: null, pass_count: 0, reason: 'no_graded_attempts', reasons: ['no_graded_attempts'] },
      expectText: '尚无已评分答卷，暂不可统计百分制均分与及格率。',
    },
    {
      name: '已评分 60 份全部缺满分基线',
      summary: { graded_count: 60, classified_count: 0, valid_count: 0, missing_baseline_count: 60, unclassified_count: 60, calculable: false, average_percentage: null, average_score: 75, average_score_calculable: true, pass_rate: null, excellent_rate: null, pass_count: 0, reason: 'missing_score_baseline', reasons: ['missing_score_baseline'] },
      expectText: '已评分 60 份，缺少评分满分基线，暂不可统计百分制均分与及格率；原始分仍会保留。',
    },
    {
      name: '旧后端无 calculable 字段但 classified_count=0、pass_rate=0',
      summary: { graded_count: 0, classified_count: 0, unclassified_count: 0, average_percentage: null, average_score: null, average_score_calculable: false, pass_rate: 0, excellent_rate: 0, pass_count: 0 },
      expectText: '尚无已评分答卷，暂不可统计百分制均分与及格率。',
    },
  ])('无有效样本不显示 0% 或失败环：$name', async ({ summary, expectText }) => {
    getGradesMock.mockResolvedValue(baseData({
      summary,
      distribution: [{ label: '90–100', count: 0 }, { label: '80–89', count: 0 }, { label: '70–79', count: 0 }, { label: '60–69', count: 0 }, { label: '0–59', count: 0 }],
      items: [],
    }))
    const wrapper = mountView()
    await flushPromises()
    const reason = wrapper.get('[data-testid="stat-not-calculable"]')
    expect(reason.text()).toContain(expectText)
    expect(wrapper.findAll('.stat-item').find(card => card.text().includes('百分制均分')).text()).toContain('—')
    expect(wrapper.findAll('.stat-item').find(card => card.text().includes('及格率')).text()).toContain('—')
    expect(wrapper.text()).not.toContain('0%')
    expect(wrapper.find('.donut').exists()).toBe(false)
    const empty = wrapper.get('[data-testid="performance-not-calculable"]')
    expect(empty.text()).toContain('暂不可统计')
    expect(empty.text()).toContain(expectText)
    expect(empty.text()).not.toContain('0%')
    expect(wrapper.find('.chart-empty').text()).toContain(expectText)
    wrapper.unmount()
  })

  it('已评分但仅有缺满分基线时显示原始均分说明，不显示 0 及格率', async () => {
    getGradesMock.mockResolvedValue(baseData({
      summary: {
        graded_count: 60, classified_count: 0, valid_count: 0, missing_baseline_count: 60, unclassified_count: 60,
        calculable: false, average_percentage: null, average_score: 75, average_score_calculable: true,
        pass_rate: null, excellent_rate: null, pass_count: 0, reason: 'missing_score_baseline', reasons: ['missing_score_baseline'],
      },
      items: [], distribution: [],
    }))
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.get('[data-testid="stat-not-calculable"]').text()).toContain('已评分原始均分 75 分，仅供参考')
    expect(wrapper.text()).not.toContain('0%')
    wrapper.unmount()
  })

  it('服务端分页、筛选与搜索：250ms 防抖、IME 组词结束才查询、切换条件重置页码', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    getGradesMock.mockResolvedValue(baseData({ total: 25 }))
    const wrapper = mountView()
    await flushPromises()
    expect(getGradesMock).toHaveBeenCalledWith('5', { page: 1, page_size: 10, sort: 'score_desc' })
    wrapper.get('button[aria-label="下一页"]').element.click()
    await flushPromises()
    expect(getGradesMock).toHaveBeenLastCalledWith('5', { page: 2, page_size: 10, sort: 'score_desc' })
    expect(wrapper.get('.pagination-bar').text()).toContain('共 25 条')

    getGradesMock.mockClear()
    const input = wrapper.get('input[aria-label="搜索学生姓名或学号"]')
    await input.setValue('目标')
    await input.trigger('input')
    expect(getGradesMock).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(200)
    expect(getGradesMock).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(60)
    await flushPromises()
    expect(getGradesMock).toHaveBeenLastCalledWith('5', { page: 1, page_size: 10, sort: 'score_desc', q: '目标' })

    await wrapper.get('select[aria-label="状态筛选"]').setValue('graded')
    await flushPromises()
    await wrapper.get('select[aria-label="百分制分段"]').setValue('excellent')
    await flushPromises()
    await wrapper.get('select[aria-label="排序"]').setValue('name')
    await flushPromises()
    expect(getGradesMock).toHaveBeenLastCalledWith('5', { page: 1, page_size: 10, sort: 'name', q: '目标', status: 'graded', score: 'excellent' })

    getGradesMock.mockClear()
    await input.trigger('compositionstart')
    await input.setValue('目标学生')
    await input.trigger('input')
    await vi.advanceTimersByTimeAsync(400)
    expect(getGradesMock).not.toHaveBeenCalled()
    await input.trigger('compositionend')
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()
    expect(getGradesMock).toHaveBeenCalledTimes(1)
    expect(getGradesMock).toHaveBeenLastCalledWith('5', { page: 1, page_size: 10, sort: 'name', q: '目标学生', status: 'graded', score: 'excellent' })
    wrapper.unmount()
  })

  it('导出当前筛选条件下的全部服务端分页结果', async () => {
    getGradesMock.mockImplementation((_examId, params) => Promise.resolve(gradePage(params.page, 201)))
    const wrapper = mountView()
    await flushPromises()
    await wrapper.get('select[aria-label="状态筛选"]').setValue('graded')
    await flushPromises()
    await wrapper.get('select[aria-label="百分制分段"]').setValue('good')
    await flushPromises()
    await wrapper.get('select[aria-label="排序"]').setValue('name')
    await flushPromises()
    await search(wrapper, '目标')
    getGradesMock.mockClear()
    wrapper.get('.export-button').element.click()
    await flushPromises()
    expect(getGradesMock).toHaveBeenNthCalledWith(1, '5', { page: 1, page_size: 100, q: '目标', status: 'graded', score: 'good', sort: 'name' })
    expect(getGradesMock).toHaveBeenNthCalledWith(2, '5', { page: 2, page_size: 100, q: '目标', status: 'graded', score: 'good', sort: 'name' })
    expect(getGradesMock).toHaveBeenNthCalledWith(3, '5', { page: 3, page_size: 100, q: '目标', status: 'graded', score: 'good', sort: 'name' })
    expect(URL.createObjectURL).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('导出第一页在途时改变筛选，后续分页仍使用点击时的条件', async () => {
    const wrapper = mountView()
    await flushPromises()
    await search(wrapper, '蓝组')
    await flushPromises()
    let first
    getGradesMock.mockImplementationOnce(() => new Promise(resolve => { first = resolve }))
    wrapper.get('.export-button').element.click()
    await search(wrapper, '绿组')
    await wrapper.get('select[aria-label="状态筛选"]').setValue('graded')
    await flushPromises()
    await wrapper.get('select[aria-label="排序"]').setValue('name')
    await flushPromises()
    getGradesMock.mockResolvedValueOnce(gradePage(2, 101))
    first(gradePage(1, 101))
    await flushPromises()
    expect(getGradesMock).toHaveBeenLastCalledWith('5', { page: 2, page_size: 100, q: '蓝组', sort: 'score_desc' })
    expect(URL.createObjectURL).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it.each(['重复', '缺页', '人数变化'])('导出期间发生%s时不下载不完整的成绩', async reason => {
    const wrapper = mountView()
    await flushPromises()
    const second = gradePage(2, 101)
    if (reason === '重复') second.data.items[0].student_id = 1
    if (reason === '缺页') second.data.items = []
    if (reason === '人数变化') second.data.total = 102
    getGradesMock.mockResolvedValueOnce(gradePage(1, 101)).mockResolvedValueOnce(second)
    wrapper.get('.export-button').element.click()
    await flushPromises()
    expect(URL.createObjectURL).not.toHaveBeenCalled()
    expect(toast).toHaveBeenCalledWith(expect.stringContaining('重新导出'), 'error')
    expect(wrapper.get('.export-button').element.disabled).toBe(false)
    wrapper.unmount()
  })

  it('离开考试页面后不再获取后续导出页或触发下载', async () => {
    const wrapper = mountView()
    await flushPromises()
    let first
    getGradesMock.mockImplementationOnce(() => new Promise(resolve => { first = resolve }))
    wrapper.get('.export-button').element.click()
    wrapper.unmount()
    first(gradePage(1, 101))
    await flushPromises()
    expect(getGradesMock).toHaveBeenCalledTimes(2)
    expect(URL.createObjectURL).not.toHaveBeenCalled()
  })

  it('慢响应不会覆盖后一次筛选结果；旧请求失败不提前结束加载，当前失败清空旧学生并可重试', async () => {
    const wrapper = mountView()
    await flushPromises()
    let resolveOld
    getGradesMock.mockImplementationOnce(() => new Promise(resolve => { resolveOld = resolve }))
    await search(wrapper, '蓝组')
    getGradesMock.mockResolvedValueOnce(gradePage(1, 1, { prefix: '绿组' }))
    await search(wrapper, '绿组')
    expect(wrapper.get('.grade-table').text()).toContain('绿组1')
    resolveOld(gradePage(1, 3, { prefix: '蓝组' }))
    await flushPromises()
    expect(wrapper.get('.grade-table').text()).toContain('绿组1')
    expect(wrapper.get('.pagination-bar').text()).toContain('共 1 条')
    expect(toast).not.toHaveBeenCalled()

    let rejectOld, rejectNew
    getGradesMock
      .mockImplementationOnce(() => new Promise((_, reject) => { rejectOld = reject }))
      .mockImplementationOnce(() => new Promise((_, reject) => { rejectNew = reject }))
    await search(wrapper, '蓝组')
    await search(wrapper, '绿组')
    rejectOld(new Error('过期'))
    await flushPromises()
    expect(wrapper.find('.exam-skeleton').exists()).toBe(true)
    expect(toast).not.toHaveBeenCalled()
    expect(wrapper.get('.export-button').element.disabled).toBe(true)
    rejectNew(new Error('离线'))
    await flushPromises()
    expect(wrapper.find('.grade-table').exists()).toBe(false)
    expect(wrapper.find('.pagination-bar').exists()).toBe(false)
    expect(wrapper.get('.export-button').element.disabled).toBe(true)
    expect(wrapper.get('[role="alert"]').text()).toContain('成绩加载失败')
    getGradesMock.mockResolvedValueOnce(gradePage(1, 1, { prefix: '绿组' }))
    wrapper.get('[role="alert"] button').element.click()
    await flushPromises()
    expect(getGradesMock).toHaveBeenLastCalledWith('5', expect.objectContaining({ q: '绿组' }))
    expect(wrapper.get('.grade-table').text()).toContain('绿组1')
    wrapper.unmount()
  })

  it('E07 强制交卷：仅从成绩行操作发起，单层确认默认焦点取消，展示人/场次/最后同步/不可撤销', async () => {
    const wrapper = mountView()
    await flushPromises()
    const alertSpy = vi.spyOn(window, 'alert').mockImplementation(() => {})
    const confirmSpy = vi.spyOn(window, 'confirm').mockImplementation(() => { throw new Error('禁止裸 confirm') })
    const forceButton = rowByText(wrapper, '周子涵').findAll('button').find(node => node.text() === '强制交卷')
    expect(forceButton).toBeTruthy()
    forceButton.element.click()
    await nextTick()
    await flushPromises()
    const dialogs = wrapper.findAll('.ta-dialog')
    expect(dialogs).toHaveLength(1)
    const dialog = dialogs[0]
    expect(dialog.get('h2').text()).toBe('强制收取周子涵的试卷？')
    const text = dialog.text()
    expect(text).toContain('随堂测验 · 函数与列表')
    expect(text).toContain('学号')
    expect(text).toContain('2026002')
    expect(text).toContain('当前状态')
    expect(text).toContain('作答中')
    expect(text).toContain('20:56:35（服务器最后保存）')
    expect(text).toContain('此操作不可撤销')
    expect(text).toContain('尚未同步的内容可能丢失')
    // 默认焦点在取消
    const cancel = dialog.get('.ta-dialog-foot [data-cancel]')
    expect(cancel.text()).toBe('取消')
    expect(document.activeElement).toBe(cancel.element)
    expect(forceSubmitMock).not.toHaveBeenCalled()
    expect(confirmSpy).not.toHaveBeenCalled()
    expect(alertSpy).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('E07 提交前重读最新状态；busy 防重入；成功后关闭并刷新列表', async () => {
    let finishForce
    forceSubmitMock.mockImplementationOnce(() => new Promise(resolve => { finishForce = resolve }))
    const wrapper = mountView()
    await flushPromises()
    rowByText(wrapper, '周子涵').findAll('button').find(node => node.text() === '强制交卷').element.click()
    await flushPromises()
    getGradesMock.mockClear()
    const confirm = wrapper.get('[data-testid="confirm-force"]')
    confirm.element.click()
    await flushPromises()
    // 先重读该生最新状态（status=in_progress + q=学号），确认仍是同一份作答中的 submission 才发起强交
    expect(getGradesMock).toHaveBeenCalledWith('5', { page: 1, page_size: 100, status: 'in_progress', q: '2026002' })
    expect(forceSubmitMock).toHaveBeenCalledTimes(1)
    expect(forceSubmitMock).toHaveBeenCalledWith('5', 12)
    expect(wrapper.get('[data-testid="confirm-force"]').attributes('disabled')).toBeDefined()
    wrapper.get('[data-testid="confirm-force"]').element.click()
    await flushPromises()
    expect(forceSubmitMock).toHaveBeenCalledTimes(1)
    getGradesMock.mockResolvedValue(baseData())
    finishForce({ data: { id: 12, status: 'submitted' } })
    await flushPromises()
    expect(wrapper.find('.ta-dialog').exists()).toBe(false)
    expect(toast).toHaveBeenCalledWith('已强制提交 周子涵 的试卷', 'success')
    expect(getGradesMock).toHaveBeenCalled()
    wrapper.unmount()
  })

  it('E07 重读发现状态已变化时不调用强交并保留原因；接口失败也保留弹窗与原因', async () => {
    const wrapper = mountView()
    await flushPromises()
    rowByText(wrapper, '周子涵').findAll('button').find(node => node.text() === '强制交卷').element.click()
    await flushPromises()
    const stale = baseData()
    stale.data.items[1].status = 'graded'
    getGradesMock.mockResolvedValueOnce(stale)
    wrapper.get('[data-testid="confirm-force"]').element.click()
    await flushPromises()
    expect(forceSubmitMock).not.toHaveBeenCalled()
    expect(wrapper.find('.ta-dialog').exists()).toBe(true)
    expect(wrapper.get('.force-error').text()).toContain('已不在作答中')
    expect(wrapper.get('.force-error').text()).toContain('未执行强制交卷')
    expect(wrapper.get('[data-testid="confirm-force"]').attributes('disabled')).toBeUndefined()

    getGradesMock.mockResolvedValue(baseData())
    forceSubmitMock.mockRejectedValueOnce({ response: { status: 500, data: { detail: { message: '服务器保存冲突，请稍后重试' } } } })
    wrapper.get('[data-testid="confirm-force"]').element.click()
    await flushPromises()
    expect(forceSubmitMock).toHaveBeenCalledTimes(1)
    expect(wrapper.find('.ta-dialog').exists()).toBe(true)
    expect(wrapper.get('.force-error').text()).toContain('服务器保存冲突，请稍后重试')
    expect(wrapper.get('[data-testid="confirm-force"]').attributes('disabled')).toBeUndefined()
    await wrapper.get('.ta-dialog-foot [data-cancel]').trigger('click')
    await flushPromises()
    expect(wrapper.find('.ta-dialog').exists()).toBe(false)
    wrapper.unmount()
  })

  it('延时：独立确认、失败保留原因与输入、成功后提交并刷新', async () => {
    extendSubmissionMock.mockRejectedValueOnce({ response: { data: { detail: { message: '累计延长不得超过 60 分钟' } } } })
    const wrapper = mountView()
    await flushPromises()
    rowByText(wrapper, '周子涵').findAll('button').find(node => node.text() === '延时').element.click()
    await nextTick()
    expect(wrapper.get('.ta-dialog h2').text()).toBe('延长个人考试时间')
    expect(wrapper.get('.ta-dialog').text()).toContain('周子涵')
    await wrapper.get('#extend-minutes').setValue(15)
    wrapper.get('[data-testid="confirm-extend"]').element.click()
    await flushPromises()
    expect(extendSubmissionMock).toHaveBeenCalledWith('5', 12, 15)
    expect(wrapper.find('.ta-dialog').exists()).toBe(true)
    expect(wrapper.get('.extend-error').text()).toContain('累计延长不得超过 60 分钟')
    expect(wrapper.get('#extend-minutes').element.value).toBe('15')
    extendSubmissionMock.mockResolvedValueOnce({ data: { id: 12 } })
    wrapper.get('[data-testid="confirm-extend"]').element.click()
    await flushPromises()
    expect(wrapper.find('.ta-dialog').exists()).toBe(false)
    expect(toast).toHaveBeenCalledWith('已为 周子涵 延长 15 分钟', 'success')
    wrapper.unmount()
  })

  it('E09 讲评与公开：时间未到/仍在作答时展示阻止原因且禁用发布；调整策略与发布分开，无越权写入', async () => {
    getGradesMock.mockResolvedValue(baseData())
    const wrapper = mountView()
    await flushPromises()
    await openPolicy(wrapper)
    let drawer = wrapper.get('.ta-drawer')
    expect(drawer.get('h2').text()).toBe('讲评与公开')
    expect(drawer.text()).toContain('随堂测验 · 函数与列表')
    expect(drawer.get('[data-testid="review-block-reason"]').text()).toBe('最晚入场时间尚未结束，暂不能发布讲评。')
    expect(drawer.get('[data-testid="publish-review"]').attributes('disabled')).toBeDefined()
    expect(drawer.text()).toContain('成绩：暂未开放，请等待教师通知。')
    expect(drawer.text()).toContain('题目与答案：讲评尚未发布，暂不可见。')
    drawer.get('[data-testid="publish-review"]').element.click()
    await flushPromises()
    expect(releaseReviewMock).not.toHaveBeenCalled()
    expect(updateExamMock).not.toHaveBeenCalled()
    // 调整策略是跳转到试卷设置，不在抽屉里静默修改公开策略
    drawer.findAll('button').find(node => node.text().includes('前往试卷设置调整策略')).element.click()
    expect(pushMock).toHaveBeenLastCalledWith('/teacher/exams/5/edit')
    wrapper.unmount()

    // 时间已到但仍有学生作答
    getGradesMock.mockResolvedValue(baseData({
      exam: { end_at: '2026-12-17T11:00:00Z' },
      summary: { in_progress_count: 1 },
    }))
    const wrapper2 = mountView()
    await flushPromises()
    await openPolicy(wrapper2)
    expect(wrapper2.get('[data-testid="review-block-reason"]').text()).toBe('仍有 1 名学生正在作答，暂不能发布讲评。')
    expect(wrapper2.get('[data-testid="publish-review"]').attributes('disabled')).toBeDefined()
    wrapper2.unmount()
  })

  it('E09 业务允许时在抽屉中发布讲评：busy 防重入、失败保留原因可重试、成功刷新', async () => {
    getGradesMock.mockResolvedValue(baseData({
      exam: { end_at: '2026-12-17T11:00:00Z', show_score_after_grading: true, show_questions_after_review: true, show_answers_after_review: true },
      summary: { in_progress_count: 0, status_counts: { scheduled: 0, ready: 1, in_progress: 0, submitted: 0, grading: 0, review_required: 0, graded: 1, missed: 0 } },
    }))
    let finishRelease
    releaseReviewMock.mockImplementationOnce(() => new Promise((resolve, reject) => { finishRelease = { resolve, reject } }))
    const wrapper = mountView()
    await flushPromises()
    await openPolicy(wrapper)
    const drawer = wrapper.get('.ta-drawer')
    expect(drawer.find('[data-testid="review-block-reason"]').exists()).toBe(false)
    const publish = drawer.get('[data-testid="publish-review"]')
    expect(publish.attributes('disabled')).toBeUndefined()
    publish.element.click()
    await flushPromises()
    expect(releaseReviewMock).toHaveBeenCalledWith('5')
    expect(wrapper.get('[data-testid="publish-review"]').attributes('disabled')).toBeDefined()
    wrapper.get('[data-testid="publish-review"]').element.click()
    await flushPromises()
    expect(releaseReviewMock).toHaveBeenCalledTimes(1)
    finishRelease.reject({ response: { status: 409, data: { detail: { message: '仍有学生正在考试，不能发布讲评' } } } })
    await flushPromises()
    expect(wrapper.get('.ta-drawer').exists()).toBe(true)
    expect(wrapper.get('.policy-error').text()).toContain('仍有学生正在考试，不能发布讲评')
    expect(wrapper.get('[data-testid="publish-review"]').attributes('disabled')).toBeUndefined()
    releaseReviewMock.mockResolvedValueOnce({ data: { id: 5 } })
    wrapper.get('[data-testid="publish-review"]').element.click()
    await flushPromises()
    expect(toast).toHaveBeenCalledWith('讲评已发布，学生将按当前公开策略看到相应内容', 'success')
    expect(wrapper.find('.ta-drawer').exists()).toBe(false)
    wrapper.unmount()
  })

  it('E09 讲评已发布时只读展示发布时间与策略，不重复发布', async () => {
    getGradesMock.mockResolvedValue(baseData({
      exam: { end_at: '2026-12-17T11:00:00Z', review_released_at: '2026-12-17T13:10:00Z', show_questions_after_review: true },
      summary: { in_progress_count: 0 },
    }))
    const wrapper = mountView()
    await flushPromises()
    await openPolicy(wrapper)
    const drawer = wrapper.get('.ta-drawer')
    expect(drawer.text()).toContain('讲评已发布：2026-12-17 21:10')
    expect(drawer.find('[data-testid="publish-review"]').exists()).toBe(false)
    expect(drawer.text()).toContain('已公开题目；标准答案仍隐藏。')
    expect(drawer.text()).toContain('成绩：暂未开放')
    wrapper.unmount()
  })

  it('只读考试不显示延时/强制交卷控制', async () => {
    getGradesMock.mockResolvedValue(baseData({ exam: { readonly: true } }))
    const wrapper = mountView()
    await flushPromises()
    const row = rowByText(wrapper, '周子涵')
    expect(row.findAll('button').some(node => ['延时', '强制交卷'].includes(node.text()))).toBe(false)
    wrapper.unmount()
  })

  it('管理员从概览进入成绩页时，返回按钮指向 /admin 而非 /teacher', async () => {
    navigation.route = { path: '/admin/exams/5/grades', params: { id: '5' }, query: { from: 'dashboard' } }
    const wrapper = mountView()
    await flushPromises()
    const backBtn = wrapper.findAll('button').find(node => node.text() === '返回管理概览')
    expect(backBtn).toBeTruthy()
    await backBtn.trigger('click')
    expect(pushMock).toHaveBeenLastCalledWith('/admin')
    wrapper.unmount()
  })

  it('T01 原始成绩与百分制口径一致：覆盖 100 满分、非 100 满分、0 分、未评分/待复核、缺分值快照', async () => {
    getGradesMock.mockResolvedValue(baseData({
      exam: { total_score: 100 },
      items: [
        { id: 11015, submission_id: 11015, student_id: 10, student_name: '学生甲', student_number: '2026010', status: 'graded', submission_status: 'graded', score: 50, max_score: 100, frozen_total_score: 100, points_snapshot_complete: true, percentage: 50 },
        { id: 11016, submission_id: 11016, student_id: 11, student_name: '学生乙', student_number: '2026011', status: 'graded', submission_status: 'graded', score: 50, max_score: 80, frozen_total_score: 80, points_snapshot_complete: true, percentage: null },
        { id: 11017, submission_id: 11017, student_id: 12, student_name: '学生丙', student_number: '2026012', status: 'graded', submission_status: 'graded', score: 0, max_score: 100, frozen_total_score: 100, points_snapshot_complete: true, percentage: 0 },
        { id: 11018, submission_id: 11018, student_id: 13, student_name: '学生丁', student_number: '2026013', status: 'review_required', submission_status: 'review_required', score: 40, max_score: 100, frozen_total_score: 100, points_snapshot_complete: true, percentage: null },
        { id: 11019, submission_id: 11019, student_id: 14, student_name: '学生戊', student_number: '2026014', status: 'graded', submission_status: 'graded', score: 50, max_score: null, frozen_total_score: null, points_snapshot_complete: false, percentage: null },
        { id: 'absent-15', submission_id: null, student_id: 15, student_name: '学生己', student_number: '2026015', status: 'submitted', submission_status: 'submitted', score: null, max_score: 100, frozen_total_score: 100, points_snapshot_complete: true, percentage: null },
      ],
    }))
    const wrapper = mountView()
    await flushPromises()
    const cellsOf = name => rowByText(wrapper, name).findAll('td').slice(4, 6).map(td => td.text())
    expect(cellsOf('学生甲')).toEqual(['50 / 100', '50'])
    expect(cellsOf('学生乙')).toEqual(['50 / 80', '62.5'])
    expect(cellsOf('学生丙')).toEqual(['0 / 100', '0'])
    expect(cellsOf('学生丁')).toEqual(['40 / 100', '—'])
    expect(cellsOf('学生戊')).toEqual(['50', '—'])
    expect(cellsOf('学生己')).toEqual(['—', '—'])
    wrapper.unmount()
  })
})
