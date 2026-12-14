import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

const navigation = vi.hoisted(() => ({ route: { params: { id: '8' }, query: {}, meta: { role: 'teacher' } }, push: vi.fn() }))

vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal()),
  useRoute: () => navigation.route,
  useRouter: () => ({ push: navigation.push }),
}))

vi.mock('../../../api/exams.js', () => ({
  examsAPI: {
    get: vi.fn(), getQuestions: vi.fn(), createQuestion: vi.fn(), updateQuestion: vi.fn(), deleteQuestion: vi.fn(), update: vi.fn(),
  },
}))

import { examsAPI } from '../../../api/exams.js'
import { toDateTimeLocal } from '../../../utils/format.js'
import ExamQuestionEditView from '../ExamQuestionEditView.vue'

describe('ExamQuestionEditView', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    navigation.route = { params: { id: '8' }, query: {}, meta: { role: 'teacher' } }
    examsAPI.get.mockResolvedValue({ data: { id: 8, title: '期中考试', status: 'draft' } })
    examsAPI.getQuestions.mockResolvedValue({ data: { items: [] } })
    examsAPI.createQuestion.mockResolvedValue({ data: { id: 91 } })
    examsAPI.update.mockResolvedValue({ data: { id: 8, title: '期中考试', status: 'draft' } })
  })

  it.each(['midterm', 'final', 'other', 'empty'])('已有草稿的发布归属与题量校验 %s', async kind => {
    examsAPI.get.mockResolvedValue({ data: { id: 8, status: 'draft', title: '考核',
      exam_kind: kind === 'empty' ? 'midterm' : kind,
      start_at: '2027-01-01T08:00:00Z', end_at: '2027-01-01T09:00:00Z' } })
    if (kind !== 'empty') examsAPI.getQuestions.mockResolvedValue({ data: { items: [
      { id: 1, prompt: 'Q', question_type: 'single_choice', options: { A: '1', B: '2' }, correct_answer: { correct: ['A'] }, points: 10 },
    ] } })
    const wrapper = mount(ExamQuestionEditView, { global: { stubs: { AppLayout: { template: '<main><slot /></main>' } } } })
    await flushPromises()
    const button = wrapper.get('.publish-button')
    if (kind === 'other' || kind === 'empty') {
      expect(button.element.disabled).toBe(true)
    } else {
      await button.trigger('click')
      await flushPromises()
      expect(examsAPI.update.mock.calls[0][1].gradebook_binding.category_key).toBe(kind)
    }
  })

  it.each([null, 7])('隐藏其他补考已占用的正考，保留自己原有的关联 %s', async (parent) => {
    const { gradebookAPI } = await import('../../../api/gradebook.js')
    const options = vi.spyOn(gradebookAPI, 'bindingOptions').mockResolvedValue({ data: { exams: [
      { id: 5, title: '空闲正考', has_makeup: false },
      { id: 6, title: '其他补考的正考', has_makeup: true },
      { id: 7, title: '已关联正考', has_makeup: true },
    ] } })
    examsAPI.get.mockResolvedValue({ data: {
      id: 8, title: '补考', course_id: 1, offering_id: 9, status: 'draft', makeup_for_id: parent,
    } })
    const wrapper = mount(ExamQuestionEditView, { global: { stubs: {
      AppLayout: { template: '<main><slot /></main>' }, TaskAudiencePicker: true, GradebookBindingField: true,
    } } })
    try {
      await flushPromises()
      const select = wrapper.get('.publish-panel select')
      const ids = select.findAll('option').slice(1).map(option => Number(option.element.value))
      expect(ids).toEqual(parent ? [5, 7] : [5])
      if (parent) expect(select.element.value).toBe(String(parent))
    } finally {
      wrapper.unmount()
      options.mockRestore()
    }
  })

  it('管理员从课程资料进入后，按真实任务归属返回资料', async () => {
    navigation.route = { params: { id: '8' }, query: { from: 'materials', course_id: '999', offering_id: '999' }, meta: { role: 'admin' } }
    examsAPI.get.mockResolvedValue({ data: { id: 8, title: '期中考试', status: 'draft', course_id: 101, offering_id: 109 } })
    const wrapper = mount(ExamQuestionEditView, { global: { stubs: { AppLayout: { template: '<main><slot /></main>' } } } })
    await flushPromises()
    expect(wrapper.find('.back-btn').text()).toContain('返回课程资料')
    await wrapper.find('.back-btn').trigger('click')
    expect(navigation.push).toHaveBeenCalledWith({ path: '/admin/materials', query: { course_id: '101', offering_id: '109' } })
  })

  it.each([
    ['admin', {}, '/admin/offerings', '返回授课安排'],
    ['teacher', {}, '/teacher/exams', '返回考试列表'],
    ['admin', { from: 'materials', course_id: '101', offering_id: '109' }, { path: '/admin/materials', query: { course_id: '101', offering_id: '109' } }, '返回课程资料'],
  ])('考试加载失败仍保留正确返回入口：%s %j', async (role, query, destination, label) => {
    navigation.route = { params: { id: '8' }, query, meta: { role } }
    examsAPI.get.mockRejectedValueOnce(new Error('unavailable'))
    const wrapper = mount(ExamQuestionEditView, { global: { stubs: { AppLayout: { template: '<main><slot /></main>' } } } })
    await flushPromises()
    expect(wrapper.find('.back-btn').text()).toContain(label)
    await wrapper.find('.back-btn').trigger('click')
    expect(navigation.push).toHaveBeenCalledWith(destination)
  })

  it('以本地时间显示 UTC 考试时间，只回写修改过的日期', async () => {
    examsAPI.get.mockResolvedValue({ data: {
      id: 8, title: '期中考试', status: 'draft',
      start_at: '2026-12-31T15:15:40', end_at: '2026-12-31T17:15:30Z',
    } })
    const wrapper = mount(ExamQuestionEditView, { global: { stubs: { AppLayout: { template: '<main><slot /></main>' } } } })
    await flushPromises()
    expect(wrapper.get('#exam-start').element.value).toBe(toDateTimeLocal('2026-12-31T15:15:40Z'))
    expect(wrapper.get('#exam-end').element.value).toBe(toDateTimeLocal('2026-12-31T17:15:30Z'))
    await wrapper.get('#exam-end').setValue('2027-01-02T01:30')
    await wrapper.get('.save-settings').trigger('click')
    await flushPromises()
    const payload = examsAPI.update.mock.calls[0][1]
    expect(payload).not.toHaveProperty('start_at')
    expect(payload.end_at).toBe(new Date('2027-01-02T01:30').toISOString())
  })

  it('使用双栏布局，并通过两个下拉框配置公开策略', async () => {
    const wrapper = mount(ExamQuestionEditView, {
      global: { stubs: { AppLayout: { template: '<main><slot /></main>' } } },
    })
    await flushPromises()

    expect(wrapper.find('.editor-shell').exists()).toBe(true)
    expect(wrapper.find('.question-workspace').exists()).toBe(true)
    expect(wrapper.find('.control-rail').exists()).toBe(true)
    expect(wrapper.findAll('.visibility-block input[type="checkbox"]')).toHaveLength(0)

    await wrapper.find('#score-visibility').setValue('after_grading')
    await wrapper.find('#review-visibility').setValue('questions_and_answers')
    await wrapper.find('.save-settings').trigger('click')
    await flushPromises()

    expect(examsAPI.update).toHaveBeenCalledWith('8', expect.objectContaining({
      show_score_after_grading: true,
      show_questions_after_review: true,
      show_answers_after_review: true,
    }))
  })

  it('新建编程题默认 active，首次保存后原地解锁 AI 配置', async () => {
    const wrapper = mount(ExamQuestionEditView, {
      global: {
        stubs: {
          AppLayout: { template: '<main><slot /></main>' },
          QeTestCases: { template: '<div data-testid="test-cases">测试用例编辑器</div>' },
          AIQuestionConfig: { props: ['questionId'], template: '<div data-testid="ai-config">AI {{ questionId }}</div>' },
        },
      },
    })
    await flushPromises()
    await wrapper.findAll('button').find((button) => button.text().includes('添加题目')).trigger('click')
    await wrapper.find('.modal-body select').setValue('code')
    await wrapper.find('textarea[placeholder="输入题目内容"]').setValue('编写求和函数')

    expect(wrapper.text()).toContain('先保存基础信息')
    await wrapper.findAll('button').find((button) => button.text() === '保存并继续配置').trigger('click')
    await flushPromises()

    expect(examsAPI.createQuestion).toHaveBeenCalledWith('8', expect.objectContaining({
      question_type: 'code', grading_mode: 'active', prompt: '编写求和函数',
    }))
    expect(wrapper.find('[data-testid="ai-config"]').text()).toContain('91')
    expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
  })
})
