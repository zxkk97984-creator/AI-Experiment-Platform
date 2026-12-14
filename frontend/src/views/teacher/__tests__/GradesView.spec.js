import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'

const toast = vi.hoisted(() => vi.fn())
const pushMock = vi.hoisted(() => vi.fn())
const getGradesMock = vi.hoisted(() => vi.fn())

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { id: '5' } }),
  useRouter: () => ({ push: pushMock }),
  createRouter: () => ({ beforeEach: vi.fn(), afterEach: vi.fn(), currentRoute: { value: {} }, push: vi.fn() }),
  createWebHistory: () => ({}),
}))
vi.mock('../../../api/exams.js', () => ({ examsAPI: { getGrades: getGradesMock } }))
vi.mock('../../../stores/app.js', () => ({ useAppStore: () => ({ showToast: toast }) }))

import GradesView from '../GradesView.vue'

enableAutoUnmount(afterEach)

function mountView() {
  return mount(GradesView, { global: { stubs: { AppLayout: { template: '<div><slot /></div>' } } } })
}

function gradePage(group, page, total) {
  const offset = (page - 1) * 100
  const items = Array.from({ length: Math.min(100, total - offset) }, (_, index) => {
    const id = offset + index + 1
    return { id, student_id: id, student_name: group + id, student_number: String(id), status: 'graded', score: 80 }
  })
  return { data: { exam: { title: '大班考试' }, items, total } }
}

describe('考试成绩总览', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.stubGlobal('URL', class extends URL {
      static createObjectURL = vi.fn(() => 'blob:test')
      static revokeObjectURL = vi.fn()
    })
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    getGradesMock.mockResolvedValue({ data: {
      exam: { title: 'Python期中测验', course_title: 'Python程序设计' },
      summary: { expected_count: 2, submitted_count: 1, graded_count: 1, average_score: 92, highest_score: 92, pass_rate: 100, excellent_rate: 100 },
      distribution: [{ label: '90–100', count: 1 }, { label: '80–89', count: 0 }],
      items: [
        { id: 1, submission_id: 7, student_name: '爱丽丝', student_number: '2023001', status: 'graded', score: 92, submitted_at: '2026-08-09T10:00:00Z' },
        { id: 'absent-2', submission_id: null, student_name: '鲍勃', student_number: '2023002', status: 'absent', score: null },
      ],
    } })
  })

  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it.each([
    ['2026-12-14T05:59:59Z', true],
    ['2026-12-14T06:00:00Z', false],
  ])('按 UTC 判断无时区的入场截止点，服务器当前时间 %s', async (now, disabled) => {
    vi.spyOn(performance, 'now').mockReturnValue(1000)
    getGradesMock.mockResolvedValue({ data: {
      exam: { server_now: now, end_at: '2026-12-14T06:00:00' },
      summary: { status_counts: { in_progress: 0 } }, items: [],
    } })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.get('.review-actions .btn-primary').element.disabled).toBe(disabled)
  })

  it('教师端和学生端一样按 UTC 解析无时区的倒计时，讲评仍等所有答卷交卷', async () => {
    vi.spyOn(performance, 'now').mockReturnValue(1000)
    getGradesMock.mockResolvedValue({ data: {
      exam: { server_now: '2026-12-14T06:00:00Z', end_at: '2026-12-14T05:55:00Z' },
      summary: { status_counts: { in_progress: 1 } },
      items: [{ id: 1, submission_id: 7, student_name: '考生', status: 'in_progress', expires_at: '2026-12-14T06:10:00' }],
      total: 1,
    } })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.get('.grade-table').text()).toContain('剩余 10:00')
    expect(wrapper.get('.review-actions .btn-primary').element.disabled).toBe(true)
  })

  it('展示统计、分布、缺考状态并进入成绩详情', async () => {
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('Python期中测验 · 成绩总览')
    expect(wrapper.text()).toContain('应考人数')
    expect(wrapper.text()).toContain('缺考')
    expect(wrapper.text()).toContain('分数分布')
    const detailButton = wrapper.findAll('button').find((button) => button.text() === '查看详情' && !button.attributes('disabled'))
    await detailButton.trigger('click')
    expect(pushMock).toHaveBeenCalledWith('/teacher/exams/5/grades/7')
  })

  it('明确使用百分制均分和服务端分类人数，未知满分不算不及格', async () => {
    getGradesMock.mockResolvedValue({ data: {
      exam: { title: '混合满分考试' },
      summary: { graded_count: 8, average_score: 120, average_percentage: 80, pass_rate: 66.7, excellent_rate: 0, classified_count: 3, unclassified_count: 5, pass_count: 2 },
      distribution: [{ label: '满分未知', count: 5 }], items: [],
    } })
    const wrapper = mountView()
    await flushPromises()
    const metric = wrapper.findAll('.summary-card').find(card => card.text().includes('百分制均分'))
    expect(metric?.text()).toContain('80')
    expect(wrapper.find('.performance-stats').text()).toContain('及格 2 人')
    expect(wrapper.find('.performance-stats').text()).toContain('未及格 1 人')
    expect(wrapper.find('.performance-stats').text()).toContain('满分未知 5 人')
  })

  it('使用服务端分页和成绩筛选，不在当前页数组上伪造总数', async () => {
    getGradesMock.mockResolvedValue({ data: {
      exam: { title: '大班考试', course_title: '课程' },
      summary: { expected_count: 25, submitted_count: 25, graded_count: 25, average_score: 80, pass_rate: 80 },
      distribution: [],
      page: 1,
      page_size: 10,
      total: 25,
      items: [{ id: 1, submission_id: 1, student_name: '目标学生', student_number: '20260001', status: 'graded', score: 80 }],
    } })
    const wrapper = mountView()
    await flushPromises()

    expect(getGradesMock).toHaveBeenCalledWith('5', { page: 1, page_size: 10, sort: 'score_desc' })
    const next = wrapper.find('button[aria-label="下一页"]')
    expect(next.exists()).toBe(true)
    await next.trigger('click')
    await flushPromises()
    expect(getGradesMock).toHaveBeenLastCalledWith('5', { page: 2, page_size: 10, sort: 'score_desc' })

    const search = wrapper.find('input[placeholder="搜索学生姓名或学号"]')
    await search.setValue('目标')
    await search.trigger('input')
    await wrapper.findAll('select')[0].setValue('graded')
    await wrapper.findAll('select')[1].setValue('excellent')
    await wrapper.findAll('select')[2].setValue('name')
    await flushPromises()
    expect(getGradesMock).toHaveBeenLastCalledWith('5', {
      page: 1,
      page_size: 10,
      q: '目标',
      status: 'graded',
      score: 'excellent',
      sort: 'name',
    })
    expect(wrapper.text()).toContain('共 25 条')
  })

  it('导出当前筛选条件下的全部服务端分页结果', async () => {
    getGradesMock.mockImplementation((_examId, params) => Promise.resolve(gradePage('学生', params.page, 201)))
    const wrapper = mountView()
    await flushPromises()
    await wrapper.findAll('select')[0].setValue('graded')
    await wrapper.findAll('select')[1].setValue('good')
    await wrapper.findAll('select')[2].setValue('name')
    await wrapper.find('input[placeholder="搜索学生姓名或学号"]').setValue('目标')
    await wrapper.find('input[placeholder="搜索学生姓名或学号"]').trigger('input')
    await flushPromises()

    getGradesMock.mockClear()
    await wrapper.find('button.export-button').trigger('click')
    await flushPromises()

    expect(getGradesMock).toHaveBeenNthCalledWith(1, '5', {
      page: 1, page_size: 100, q: '目标', status: 'graded', score: 'good', sort: 'name',
    })
    expect(getGradesMock).toHaveBeenNthCalledWith(2, '5', {
      page: 2, page_size: 100, q: '目标', status: 'graded', score: 'good', sort: 'name',
    })
    expect(getGradesMock).toHaveBeenNthCalledWith(3, '5', {
      page: 3, page_size: 100, q: '目标', status: 'graded', score: 'good', sort: 'name',
    })
  })

  it.each(['筛选', '校时'])('%s的慢响应不会覆盖后一次筛选结果', async source => {
    const wrapper = mountView()
    await flushPromises()
    const search = wrapper.get('input[placeholder="搜索学生姓名或学号"]')
    let resolveOld
    getGradesMock.mockImplementationOnce(() => new Promise(resolve => { resolveOld = resolve }))
    if (source === '筛选') await search.setValue('蓝组')
    else window.dispatchEvent(new Event('focus'))

    getGradesMock.mockResolvedValueOnce(gradePage('绿组', 1, 1))
    await search.setValue('绿组')
    await flushPromises()
    expect(wrapper.get('.grade-table').text()).toContain('绿组1')
    resolveOld(gradePage('蓝组', 1, 3))
    await flushPromises()
    expect(wrapper.get('.grade-table').text()).toContain('绿组1')
    expect(wrapper.get('.pagination-bar').text()).toContain('共 1 条')
  })

  it('过期的异常不提前结束加载；当前筛选失败时不显示旧学生，可按现有条件重试', async () => {
    const wrapper = mountView()
    await flushPromises()
    const search = wrapper.get('input[placeholder="搜索学生姓名或学号"]')
    let rejectOld, rejectNew
    getGradesMock
      .mockImplementationOnce(() => new Promise((_, reject) => { rejectOld = reject }))
      .mockImplementationOnce(() => new Promise((_, reject) => { rejectNew = reject }))
    await search.setValue('蓝组')
    await search.setValue('绿组')
    rejectOld(new Error('过期'))
    await flushPromises()
    expect(wrapper.find('.loading-list').exists()).toBe(true)
    expect(toast).not.toHaveBeenCalled()
    expect(wrapper.get('.export-button').element.disabled).toBe(true)
    rejectNew(new Error('离线'))
    await flushPromises()
    expect(wrapper.find('.grade-table').exists()).toBe(false)
    expect(wrapper.find('.pagination-bar').exists()).toBe(false)
    expect(wrapper.get('.export-button').element.disabled).toBe(true)
    getGradesMock.mockResolvedValueOnce(gradePage('绿组', 1, 1))
    await wrapper.get('[role="alert"] button').trigger('click')
    await flushPromises()
    expect(getGradesMock).toHaveBeenLastCalledWith('5', expect.objectContaining({ q: '绿组' }))
    expect(wrapper.get('.grade-table').text()).toContain('绿组1')
  })

  it('导出第一页在途时改变筛选，后续分页仍使用点击时的条件', async () => {
    const wrapper = mountView()
    await flushPromises()
    const search = wrapper.get('input[placeholder="搜索学生姓名或学号"]')
    await search.setValue('蓝组')
    await flushPromises()
    let first
    getGradesMock.mockImplementationOnce(() => new Promise(resolve => { first = resolve }))
    await wrapper.get('.export-button').trigger('click')
    await search.setValue('绿组')
    await wrapper.findAll('select')[0].setValue('graded')
    await wrapper.findAll('select')[2].setValue('name')
    await flushPromises()
    getGradesMock.mockResolvedValueOnce(gradePage('蓝组', 2, 101))
    first(gradePage('蓝组', 1, 101))
    await flushPromises()
    expect(getGradesMock).toHaveBeenLastCalledWith('5', { page: 2, page_size: 100, q: '蓝组', sort: 'score_desc' })
    expect(URL.createObjectURL).toHaveBeenCalledTimes(1)
  })

  it.each(['重复', '缺页', '人数变化'])('导出期间发生%s时不下载不完整的成绩', async reason => {
    const wrapper = mountView()
    await flushPromises()
    const second = gradePage('蓝组', 2, 101)
    if (reason === '重复') second.data.items[0].student_id = 1
    if (reason === '缺页') second.data.items = []
    if (reason === '人数变化') second.data.total = 102
    getGradesMock.mockResolvedValueOnce(gradePage('蓝组', 1, 101)).mockResolvedValueOnce(second)
    await wrapper.get('.export-button').trigger('click')
    await flushPromises()
    expect(URL.createObjectURL).not.toHaveBeenCalled()
    expect(toast).toHaveBeenCalledWith(expect.stringContaining('重新导出'), 'error')
    expect(wrapper.get('.export-button').element.disabled).toBe(false)
  })

  it('离开考试页面后不再获取后续导出页或触发下载', async () => {
    const wrapper = mountView()
    await flushPromises()
    let first
    getGradesMock.mockImplementationOnce(() => new Promise(resolve => { first = resolve }))
    await wrapper.get('.export-button').trigger('click')
    wrapper.unmount()
    first(gradePage('蓝组', 1, 101))
    await flushPromises()
    expect(getGradesMock).toHaveBeenCalledTimes(2)
    expect(URL.createObjectURL).not.toHaveBeenCalled()
  })
})
