import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { nextTick } from 'vue'

const mocks = vi.hoisted(() => ({ teacherGrades: vi.fn(), push: vi.fn(), downloadBlob: vi.fn() }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: mocks.push }) }))
vi.mock('../../../api/statistics.js', () => ({ statisticsAPI: { teacherGrades: mocks.teacherGrades } }))
vi.mock('../../../api/accountManagement.js', async (original) => ({ ...(await original()), downloadBlob: mocks.downloadBlob }))

import GradeStatisticsView from '../GradeStatisticsView.vue'

const AppLayoutStub = { template: '<div><slot /></div>' }
const mounted = []
async function open(data) {
  mocks.teacherGrades.mockResolvedValueOnce({ data })
  const wrapper = mount(GradeStatisticsView, { attachTo: document.body, global: { stubs: { AppLayout: AppLayoutStub, Teleport: true } } })
  mounted.push(wrapper)
  await flushPromises()
  return wrapper
}
function overviewData(overrides = {}, exams = []) {
  return {
    course_count: 1, active_course_count: 1, exam_count: exams.length,
    graded_count: 0, valid_count: 0, classified_count: 0, unclassified_count: 0, missing_baseline_count: 0,
    pass_count: 0, average_percentage: null, pass_rate: null, excellent_rate: null,
    calculable: false, reason: 'no_graded_attempts', as_of: '2026-12-17T10:00:00Z',
    ...overrides,
    exams,
  }
}
async function chooseOption(wrapper, ariaLabel, optionText) {
  await wrapper.get(`button[aria-label="${ariaLabel}"]`).trigger('click')
  await nextTick()
  const option = wrapper.findAll('[role="option"]').find(item => item.text().replace(/\s+/g, ' ').includes(optionText))
  if (!option) throw new Error(`option not found: ${optionText}`)
  await option.trigger('click')
  await nextTick()
}

describe('跨课程成绩统计 G05', () => {
  beforeEach(() => {
    vi.resetAllMocks()
  })
  afterEach(() => {
    for (const wrapper of mounted.splice(0)) { try { wrapper.unmount() } catch { /* unmounted */ } }
    document.body.innerHTML = ''
  })

  it('按有效原始满分展示混合满分考试均分，并说明部分缺满分被排除', async () => {
    const exam = { id: 1, title: '200分考试', course_id: 1, course_title: '数据结构', status: 'published', expected_count: 10, graded_count: 10, classified_count: 8, valid_count: 8, unclassified_count: 2, missing_baseline_count: 2, pass_count: 8, average_score: 160, average_percentage: 80, pass_rate: 100, excellent_rate: 50, calculable: true, reason: null, route: '/teacher/exams/1/grades' }
    const wrapper = await open(overviewData({ graded_count: 10, classified_count: 8, valid_count: 8, unclassified_count: 2, missing_baseline_count: 2, pass_count: 8, average_score: 160, average_percentage: 80, pass_rate: 100, calculable: true, reason: null, course_count: 1, exam_count: 1 }, [exam]))
    expect(wrapper.text()).toContain('考试成绩统计')
    const summary = wrapper.get('.gb-stats-summary').text()
    expect(summary).toContain('已评分 10 份')
    expect(summary).toContain('有效样本 8 份')
    expect(summary).toContain('均分 80.0')
    expect(summary).toContain('及格率 100%')
    expect(summary).toContain('缺满分 2 份未计入比率')
    const row = wrapper.get('.gb-stats-table tbody tr')
    expect(row.get('.gb-stats-avg').text()).toBe('80')
    expect(row.get('.gb-stats-pass').text()).toBe('100%')
    expect(wrapper.text()).not.toContain('160')
    expect(wrapper.get('.gb-stats-warning').text()).toContain('2 份已评分成绩缺少有效满分基线')
    expect(wrapper.get('.gb-stats-warning').text()).toContain('有效样本 8 份')
    expect(wrapper.get('.gb-stats-missing-note').text()).toContain('及格 8/8 人')
    expect(wrapper.text()).toContain('统计快照时间')
    expect(wrapper.find('.donut').exists()).toBe(false)
  })

  it('已评分 60 份但全部缺满分基线：均分缺满分、及格率暂不可算，不显示假 0% 或失败圆环', async () => {
    const exam = { id: 1, title: '期中测验 · 函数与数据结构', course_id: 1, course_title: '数据结构', status: 'published', expected_count: 60, graded_count: 60, classified_count: 0, valid_count: 0, unclassified_count: 60, missing_baseline_count: 60, pass_count: 0, average_percentage: null, pass_rate: null, excellent_rate: null, calculable: false, reason: 'missing_score_baseline', route: '/teacher/exams/1/grades' }
    const wrapper = await open(overviewData({ graded_count: 60, classified_count: 0, valid_count: 0, unclassified_count: 60, missing_baseline_count: 60, pass_count: 0, average_percentage: null, pass_rate: null, calculable: false, reason: 'missing_score_baseline' }, [exam]))
    const summary = wrapper.get('.gb-stats-summary').text()
    expect(summary).toContain('已评分 60 份')
    expect(summary).toContain('有效样本 0 份')
    expect(wrapper.get('.gb-stats-overall-avg').text()).toBe('暂不可算')
    expect(wrapper.get('.gb-stats-overall-pass').text()).toBe('暂不可算')
    const row = wrapper.get('.gb-stats-table tbody tr')
    expect(row.get('.gb-stats-avg').text()).toBe('缺满分')
    expect(row.get('.gb-stats-pass').text()).toBe('暂不可算')
    expect(row.get('.gb-stats-avg').text()).not.toBe('0')
    expect(row.get('.gb-stats-pass').text()).not.toBe('0%')
    expect(wrapper.get('.gb-stats-warning').text()).toContain('60 份已评分成绩缺少有效原始满分')
    expect(wrapper.get('.gb-stats-warning').text()).toContain('原始得分已保留')
    expect(wrapper.get('.gb-stats-warning').text()).toContain('不会按当前试题分值回填')
    expect(wrapper.get('.gb-stats-missing-note').text()).toContain('缺少评分基线')
    expect(wrapper.find('.donut').exists()).toBe(false)
    expect(wrapper.find('[style*="conic-gradient"]').exists()).toBe(false)
  })

  it('尚无评分：明确说明尚无评分与原因，操作显示查看名单', async () => {
    const exam = { id: 2, title: '期末上机考试', course_id: 1, course_title: '数据结构', status: 'published', expected_count: 60, graded_count: 0, classified_count: 0, valid_count: 0, unclassified_count: 0, missing_baseline_count: 0, pass_count: 0, average_percentage: null, pass_rate: null, calculable: false, reason: 'no_graded_attempts', route: '/teacher/exams/2/grades' }
    const wrapper = await open(overviewData({ graded_count: 0, exam_count: 1, reason: 'no_graded_attempts' }, [exam]))
    expect(wrapper.get('.gb-stats-overall-avg').text()).toBe('暂不可算')
    expect(wrapper.get('.gb-stats-overall-pass').text()).toBe('暂不可算')
    expect(wrapper.text()).toContain('尚无评分：已评分 0 份，暂无可统计样本')
    const row = wrapper.get('.gb-stats-table tbody tr')
    expect(row.get('.gb-stats-avg').text()).toBe('尚无评分')
    expect(row.get('.gb-stats-pass').text()).toBe('暂不可算')
    expect(row.text()).toContain('查看名单')
    expect(row.get('.gb-stats-open').text()).toBe('查看名单')
    await row.get('.gb-stats-open').trigger('click')
    expect(mocks.push).toHaveBeenCalledWith('/teacher/exams/2/grades')
  })

  it('真实 0 分与无人及格的 0% 及格率照常参与统计并显示 0%', async () => {
    const exam = { id: 3, title: '机房测验', course_id: 1, course_title: '程序设计', status: 'published', expected_count: 10, graded_count: 10, classified_count: 10, valid_count: 10, unclassified_count: 0, missing_baseline_count: 0, pass_count: 0, pass_rate: 0, excellent_rate: 0, average_percentage: 0, calculable: true, reason: null, route: '/teacher/exams/3/grades' }
    const wrapper = await open(overviewData({ graded_count: 10, classified_count: 10, valid_count: 10, unclassified_count: 0, missing_baseline_count: 0, pass_count: 0, average_percentage: 0, pass_rate: 0, excellent_rate: 0, calculable: true, reason: null, exam_count: 1 }, [exam]))
    expect(wrapper.get('.gb-stats-overall-avg').text()).toBe('0.0')
    expect(wrapper.get('.gb-stats-overall-pass').text()).toBe('0%')
    const row = wrapper.get('.gb-stats-table tbody tr')
    expect(row.get('.gb-stats-avg').text()).toBe('0')
    expect(row.get('.gb-stats-pass').text()).toBe('0%')
    expect(row.text()).toContain('查看明细')
    expect(wrapper.find('.gb-stats-warning').exists()).toBe(false)
    expect(wrapper.get('.gb-stats-summary').text()).not.toContain('暂不可算')
  })

  it('保留跨课程筛选、状态筛选、搜索与清除；总览跟随筛选范围，权限范围只来自服务端返回', async () => {
    const examA = { id: 1, title: '期中测验', course_id: 1, course_title: '数据结构', status: 'published', expected_count: 20, graded_count: 10, classified_count: 10, valid_count: 10, pass_count: 5, average_percentage: 60, pass_rate: 50, calculable: true, route: '/teacher/exams/1/grades' }
    const examB = { id: 2, title: '期中补考', course_id: 1, course_title: '数据结构', status: 'draft', expected_count: 5, graded_count: 0, classified_count: 0, valid_count: 0, average_percentage: null, pass_rate: null, calculable: false, reason: 'no_graded_attempts', route: '/teacher/exams/2/grades' }
    const examC = { id: 3, title: '算法期末', course_id: 2, course_title: '算法设计', status: 'published', expected_count: 30, graded_count: 0, classified_count: 0, valid_count: 0, average_percentage: null, pass_rate: null, calculable: false, reason: 'no_graded_attempts', route: '/teacher/exams/3/grades' }
    const data = overviewData({ graded_count: 10, classified_count: 10, valid_count: 10, pass_count: 5, average_percentage: 60, pass_rate: 50, calculable: true, course_count: 2, exam_count: 3 }, [examA, examB, examC])
    const wrapper = await open(data)
    expect(wrapper.findAll('.gb-stats-table tbody tr')).toHaveLength(3)
    expect(wrapper.text()).toContain('算法设计')
    expect(wrapper.text()).not.toContain('不存在的课程')
    // 课程筛选 → 算法设计（唯一考试尚无评分）→ 总览不可算，不误用全量 60.0。
    await chooseOption(wrapper, '按课程筛选', '算法设计')
    expect(wrapper.findAll('.gb-stats-table tbody tr')).toHaveLength(1)
    expect(wrapper.get('.gb-stats-table tbody tr').text()).toContain('算法期末')
    expect(wrapper.get('.gb-stats-overall-avg').text()).toBe('暂不可算')
    expect(wrapper.get('.gb-stats-overall-pass').text()).toBe('暂不可算')
    expect(wrapper.text()).toContain('已评分 0 份')
    // 清除筛选恢复全部。
    await wrapper.get('.gb-stats-clear').trigger('click'); await nextTick()
    expect(wrapper.findAll('.gb-stats-table tbody tr')).toHaveLength(3)
    // 状态筛选 → 草稿。
    await chooseOption(wrapper, '按考试状态筛选', '草稿')
    expect(wrapper.findAll('.gb-stats-table tbody tr')).toHaveLength(1)
    expect(wrapper.get('.gb-stats-table tbody tr').text()).toContain('期中补考')
    await wrapper.get('.gb-stats-clear').trigger('click'); await nextTick()
    // 搜索考试名称。
    await wrapper.get('input[aria-label="搜索考试名称"]').setValue('算法')
    expect(wrapper.findAll('.gb-stats-table tbody tr')).toHaveLength(1)
    expect(wrapper.get('.gb-stats-table tbody tr').text()).toContain('算法期末')
    await wrapper.get('input[aria-label="搜索考试名称"]').setValue('没有这个考试')
    expect(wrapper.findAll('.gb-stats-table tbody tr')).toHaveLength(0)
    expect(wrapper.text()).toContain('没有符合筛选条件的考试')
    await wrapper.get('.gb-stats-clear').trigger('click'); await nextTick()
    // 导出按钮在有数据时可用；空数据时禁用。
    expect(wrapper.get('.gb-stats-export').element.disabled).toBe(false)
  })

  it('导出当前筛选范围的统计 CSV，文件名标明课程且不把空值写成 0', async () => {
    const examA = { id: 1, title: '期中测验', course_id: 1, course_title: '数据结构', status: 'published', expected_count: 60, graded_count: 60, classified_count: 0, valid_count: 0, unclassified_count: 60, missing_baseline_count: 60, pass_count: 0, average_percentage: null, pass_rate: null, calculable: false, reason: 'missing_score_baseline', route: '/teacher/exams/1/grades' }
    const wrapper = await open(overviewData({ graded_count: 60, valid_count: 0, missing_baseline_count: 60, exam_count: 1, reason: 'missing_score_baseline' }, [examA]))
    await wrapper.get('.gb-stats-export').trigger('click')
    expect(mocks.downloadBlob).toHaveBeenCalledTimes(1)
    const [blob, filename] = mocks.downloadBlob.mock.calls[0]
    expect(filename).toBe('考试成绩统计-全部课程.csv')
    expect(blob.type).toContain('text/csv')
    const text = await new Promise((resolve, reject) => {
      const reader = new FileReader()
      reader.onload = () => resolve(String(reader.result))
      reader.onerror = () => reject(reader.error)
      reader.readAsText(blob)
    })
    expect(text).toContain('期中测验,数据结构,已发布,60,60,0,60,,暂不可算,0,缺少评分基线（原始满分）')
    expect(text).not.toContain('0%')
    await chooseOption(wrapper, '按课程筛选', '数据结构')
    await wrapper.get('.gb-stats-export').trigger('click')
    expect(mocks.downloadBlob.mock.calls[1][1]).toBe('考试成绩统计-数据结构.csv')
  })

  it('加载失败常驻提示并可重试；重试成功后展示数据', async () => {
    mocks.teacherGrades.mockRejectedValueOnce({ response: { data: { detail: { message: '统计服务暂时不可用' } } } })
    const wrapper = mount(GradeStatisticsView, { attachTo: document.body, global: { stubs: { AppLayout: AppLayoutStub, Teleport: true } } })
    mounted.push(wrapper)
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('统计服务暂时不可用')
    const retry = wrapper.findAll('button').find(button => button.text().trim() === '重试')
    mocks.teacherGrades.mockResolvedValueOnce({ data: overviewData({ exam_count: 0 }, []) })
    await retry.trigger('click'); await flushPromises()
    expect(wrapper.text()).toContain('暂无考试')
    expect(wrapper.text()).not.toContain('统计服务暂时不可用')
  })

  it('暂无考试时显示空态，不显示指标假 0% 与异常圆环', async () => {
    const wrapper = await open(overviewData({ exam_count: 0 }, []))
    expect(wrapper.text()).toContain('暂无考试')
    expect(wrapper.get('.gb-stats-overall-avg').text()).toBe('暂不可算')
    expect(wrapper.get('.gb-stats-overall-pass').text()).toBe('暂不可算')
    expect(wrapper.get('.gb-stats-export').element.disabled).toBe(true)
    expect(wrapper.find('.donut').exists()).toBe(false)
  })

  it('T08：同课程同名考试展示学期、教学班名称与编码，并支持按学期/教学班筛选与关键词搜索', async () => {
    const exam1 = {
      id: 369, title: 'Python 与 AI 实验全流程 章节测验', course_id: 118, course_title: 'Python 与 AI 实验全流程', course_code: 'AI101',
      offering_id: 169, offering_code: 'AI101-2026-2027-1-01', class_name: 'Python 与 AI 实验全流程 · 2025级人工智能1-2班旗舰班',
      term_id: 11, term_name: '2026-2027 学年第一学期（秋季）', status: 'published',
      expected_count: 52, graded_count: 50, classified_count: 50, valid_count: 50, pass_count: 45,
      average_percentage: 82, pass_rate: 90, calculable: true, route: '/teacher/exams/369/grades',
    }
    const exam2 = {
      id: 405, title: 'Python 与 AI 实验全流程 章节测验', course_id: 118, course_title: 'Python 与 AI 实验全流程', course_code: 'AI101',
      offering_id: 184, offering_code: 'AI101-2026-2027-1-04', class_name: 'Python 与 AI 实验全流程 · 2024级人工智能重修与平行班',
      term_id: 12, term_name: '2025-2026 学年第二学期（春季）', status: 'published',
      expected_count: 36, graded_count: 36, classified_count: 36, valid_count: 36, pass_count: 27,
      average_percentage: 70, pass_rate: 75, calculable: true, route: '/teacher/exams/405/grades',
    }
    const wrapper = await open(overviewData({
      course_count: 1, exam_count: 2, graded_count: 86, classified_count: 86, valid_count: 86,
      pass_count: 72, average_percentage: 77, pass_rate: 83.7, calculable: true, reason: null,
    }, [exam1, exam2]))
    const trs = wrapper.findAll('.gb-stats-table tbody tr')
    expect(trs).toHaveLength(2)
    expect(trs[0].text()).toContain('AI101-2026-2027-1-01')
    expect(trs[0].text()).toContain('2025级人工智能1-2班旗舰班')
    expect(trs[0].text()).toContain('2026-2027 学年第一学期（秋季）')
    expect(trs[1].text()).toContain('AI101-2026-2027-1-04')
    expect(trs[1].text()).toContain('2024级人工智能重修与平行班')
    expect(trs[1].text()).toContain('2025-2026 学年第二学期（春季）')

    // 按教学班筛选
    await chooseOption(wrapper, '按教学班筛选', 'AI101-2026-2027-1-04')
    expect(wrapper.findAll('.gb-stats-table tbody tr')).toHaveLength(1)
    expect(wrapper.get('.gb-stats-table tbody tr').text()).toContain('36')
    await wrapper.get('.gb-stats-clear').trigger('click'); await nextTick()

    // 按学期筛选
    await chooseOption(wrapper, '按学期筛选', '2026-2027 学年第一学期（秋季）')
    expect(wrapper.findAll('.gb-stats-table tbody tr')).toHaveLength(1)
    expect(wrapper.get('.gb-stats-table tbody tr').text()).toContain('AI101-2026-2027-1-01')
    await wrapper.get('.gb-stats-clear').trigger('click'); await nextTick()

    // 按教学班编码搜索
    await wrapper.get('input[aria-label="搜索考试名称"]').setValue('1-04')
    expect(wrapper.findAll('.gb-stats-table tbody tr')).toHaveLength(1)
    expect(wrapper.get('.gb-stats-table tbody tr').text()).toContain('2024级人工智能重修与平行班')

    // CSV 导出包含学期与教学班编码
    await wrapper.get('.gb-stats-export').trigger('click')
    const blob = mocks.downloadBlob.mock.calls.at(-1)[0]
    const csvText = await new Promise((resolve, reject) => {
      const reader = new FileReader()
      reader.onload = () => resolve(String(reader.result))
      reader.onerror = () => reject(reader.error)
      reader.readAsText(blob)
    })
    expect(csvText).toContain('学期,教学班,教学班编码')
    expect(csvText).toContain('AI101-2026-2027-1-04')
  })
})
