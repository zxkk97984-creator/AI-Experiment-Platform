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
    importAudienceStudents: vi.fn(), get: vi.fn(), getQuestions: vi.fn(), createQuestion: vi.fn(), updateQuestion: vi.fn(), deleteQuestion: vi.fn(), update: vi.fn(),
  },
}))

import { examsAPI } from '../../../api/exams.js'
import { useAppStore } from '../../../stores/app.js'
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

  describe('CSV 名单导入', () => {
    const draft = {
      id: 8, title: '考试', status: 'draft', whitelist_student_ids: [1], excluded_student_ids: [],
      start_at: '2027-01-01T08:00:00Z', end_at: '2027-01-01T09:00:00Z',
    }

    async function openEditor({ onTestFinished }) {
      examsAPI.get.mockResolvedValue({ data: { ...draft } })
      examsAPI.getQuestions.mockResolvedValue({ data: { items: [
        { id: 1, prompt: 'Q', question_type: 'single_choice', options: { A: '1', B: '2' }, correct_answer: { correct: ['A'] }, points: 10 },
      ] } })
      const wrapper = mount(ExamQuestionEditView, {
        attachTo: document.body,
        global: { stubs: { AppLayout: { template: '<main><slot /></main>' } } },
      })
      onTestFinished(() => wrapper.unmount())
      await flushPromises()
      return wrapper
    }

    async function upload(wrapper, kind = 'include') {
      const input = wrapper.get('#audience-csv-exam-8-' + kind)
      const file = new File(['学号\n001'], '学生.csv')
      Object.defineProperty(input.element, 'files', { configurable: true, value: [file] })
      await input.trigger('change')
      await flushPromises()
    }

    it('部分成功保留跳过原因，同时保留手改标题，保存时不覆盖刚导入的学生', async ctx => {
      const wrapper = await openEditor(ctx)
      await wrapper.get('#exam-title').setValue('未保存标题')
      examsAPI.importAudienceStudents.mockResolvedValueOnce({ data: {
        created: 1, updated: 1, skipped: 2, errors: [{ row: 3, message: '学生不在本班' }],
      } })
      examsAPI.get.mockResolvedValue({ data: { ...draft, whitelist_student_ids: [1, 3] } })
      await upload(wrapper)
      expect(useAppStore().toastType).toBe('warning')
      expect(wrapper.text()).toContain('跳过 2')
      expect(wrapper.text()).toContain('第 3 行')
      expect(wrapper.text()).toContain('学生不在本班')
      expect(wrapper.text()).toContain('学生 #3')
      await wrapper.get('.save-settings').trigger('click')
      await flushPromises()
      expect(examsAPI.update).toHaveBeenCalledWith('8', expect.objectContaining({
        title: '未保存标题', whitelist_student_ids: [1, 3],
      }))
    })

    for (const skipped of [0, 2]) it(`没有有效行（跳过 ${skipped} 行）不报成功、不刷新编辑器`, async ctx => {
      const wrapper = await openEditor(ctx)
      examsAPI.importAudienceStudents.mockResolvedValueOnce({ data: { created: 0, updated: 0, skipped, errors: [] } })
      await upload(wrapper)
      expect(useAppStore().toastType).toBe('warning')
      expect(wrapper.text()).toContain('未导入')
      expect(examsAPI.get).toHaveBeenCalledTimes(1)
      expect(examsAPI.getQuestions).toHaveBeenCalledTimes(1)
      expect(wrapper.get('.save-settings').element.disabled).toBe(false)
    })

    it('提交和回读期间禁用并发保存；回读出错只重取名单，不重发 CSV', async ctx => {
      const wrapper = await openEditor(ctx)
      let finish
      examsAPI.importAudienceStudents.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
      expect(wrapper.get('.publish-button').element.disabled).toBe(false)
      await upload(wrapper, 'exclude')
      expect(wrapper.get('.save-settings').element.disabled).toBe(true)
      expect(wrapper.get('.publish-button').element.disabled).toBe(true)
      expect(wrapper.get('#audience-csv-exam-8-include').element.disabled).toBe(true)
      examsAPI.get.mockRejectedValueOnce(new Error('network'))
      finish({ data: { created: 1, updated: 0, skipped: 0 } })
      await flushPromises()
      expect(wrapper.get('.save-settings').element.disabled).toBe(true)
      expect(wrapper.text()).toContain('名单刷新失败')
      examsAPI.get.mockResolvedValue({ data: { ...draft, excluded_student_ids: [4] } })
      await wrapper.get('.audience-picker [role="alert"] button').trigger('click')
      await flushPromises()
      expect(examsAPI.importAudienceStudents).toHaveBeenCalledTimes(1)
      expect(wrapper.get('.save-settings').element.disabled).toBe(false)
      await wrapper.get('.save-settings').trigger('click')
      expect(examsAPI.update.mock.calls[0][1].excluded_student_ids).toEqual([4])
    })

    it('手动改动名单后先保存，避免 CSV 回读冲掉未保存的移除', async ctx => {
      const wrapper = await openEditor(ctx)
      await wrapper.get('.student-tag button').trigger('click')
      expect(wrapper.get('#audience-csv-exam-8-exclude').element.disabled).toBe(true)
      expect(wrapper.text()).toContain('请先保存')
      expect(wrapper.get('.save-settings').element.disabled).toBe(false)
    })

    it('上传途中断网先回读确认名单，不把未知结果当作导入成功或自动重传', async ctx => {
      const wrapper = await openEditor(ctx)
      examsAPI.importAudienceStudents.mockRejectedValueOnce(new Error('timeout'))
      examsAPI.get.mockResolvedValueOnce({ data: { ...draft, whitelist_student_ids: [1, 3] } })
      await upload(wrapper)
      expect(wrapper.text()).toContain('无法确认')
      expect(wrapper.text()).toContain('学生 #3')
      expect(examsAPI.importAudienceStudents).toHaveBeenCalledTimes(1)
      expect(wrapper.get('.save-settings').element.disabled).toBe(false)
    })

    it('服务端拒绝时展示具体原因并允许重新导入', async ctx => {
      const wrapper = await openEditor(ctx)
      examsAPI.importAudienceStudents.mockRejectedValueOnce({ response: { status: 422, data: { detail: { message: 'CSV 超出限制' } } } })
      await upload(wrapper)
      expect(wrapper.get('.audience-picker [role="alert"]').text()).toContain('CSV 超出限制')
      expect(wrapper.get('#audience-csv-exam-8-include').element.disabled).toBe(false)
      expect(examsAPI.get).toHaveBeenCalledTimes(1)
    })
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

  async function openNew() {
    const wrapper = mount(ExamQuestionEditView, { global: { stubs: { AppLayout: { template: '<main><slot /></main>' } } } })
    await flushPromises()
    await wrapper.get('.add-question').trigger('click')
    await wrapper.get('.modal-body select').setValue('true_false')
    await wrapper.get('textarea[placeholder="输入题目内容"]').setValue('题目草稿')
    return wrapper
  }
  it('新建题迟到响应：双击只新增一次；保存中不能关闭、切题或编辑', async () => {
    let finish
    examsAPI.createQuestion.mockImplementation(() => new Promise(resolve => { finish = resolve }))
    const wrapper = await openNew()
    const button = wrapper.get('.modal-actions .btn-accent')
    await Promise.all([button.trigger('click'), button.trigger('click')])
    expect(examsAPI.createQuestion).toHaveBeenCalledTimes(1)
    expect(button.element.disabled).toBe(true)
    expect(wrapper.get('.modal-close').element.disabled).toBe(true)
    expect(wrapper.get('.modal-body').attributes('inert')).toBeDefined()
    await wrapper.get('.modal-overlay').trigger('click')
    expect(wrapper.get('.modal-card').text()).toContain('保存中')
    finish({ data: { id: 41 } })
    await flushPromises()
    expect(wrapper.find('.modal-card').exists()).toBe(false)
    wrapper.unmount()
  })

  it('明确的校验失败后保留输入并允许修正重试', async () => {
    examsAPI.createQuestion.mockRejectedValueOnce({ response: { status: 422, data: { detail: { message: '校验失败' } } } })
    const wrapper = await openNew()
    const button = wrapper.get('.modal-actions .btn-accent')
    await button.trigger('click')
    await flushPromises()
    expect(wrapper.get('.modal-body').attributes('inert')).toBeUndefined()
    expect(wrapper.get('.modal-body textarea').element.value).toBe('题目草稿')
    expect(button.element.disabled).toBe(false)
    await button.trigger('click')
    await flushPromises()
    expect(examsAPI.createQuestion).toHaveBeenCalledTimes(2)
    expect(wrapper.find('.modal-card').exists()).toBe(false)
    wrapper.unmount()
  })

  it('新建请求结果不明时先重新读取列表，提示同题干但不自动关联或重发', async () => {
    const wrapper = await openNew()
    examsAPI.createQuestion.mockRejectedValueOnce(new Error('response lost'))
    examsAPI.getQuestions.mockResolvedValueOnce({ data: { items: [{ id: 91, question_type: 'true_false', prompt: '题目草稿', points: 1 }] } })
    await wrapper.get('.modal-actions .btn-accent').trigger('click')
    await flushPromises()
    expect(wrapper.get('.modal-card [role="alert"]').text()).toContain('1 道相同题干')
    expect(wrapper.get('.modal-actions .btn-accent').element.disabled).toBe(true)
    await wrapper.vm.save()
    expect(examsAPI.createQuestion).toHaveBeenCalledTimes(1)
    expect(examsAPI.updateQuestion).not.toHaveBeenCalled()
    expect(wrapper.get('#exam-question-title').text()).toBe('新建题目')
    await wrapper.get('.modal-close').trigger('click')
    expect(wrapper.text()).toContain('题目草稿')
    wrapper.unmount()
  })

  it('服务异常且核对失败时保留表单，重查完成后仍需明确确认再保存', async () => {
    const wrapper = await openNew()
    examsAPI.createQuestion.mockRejectedValueOnce({ response: { status: 503 } })
    examsAPI.getQuestions.mockRejectedValueOnce(new Error('unavailable'))
    await wrapper.get('.modal-actions .btn-accent').trigger('click')
    await flushPromises()
    expect(wrapper.get('.modal-body textarea').element.value).toBe('题目草稿')
    await wrapper.get('.modal-card [role="alert"] button').trigger('click')
    await flushPromises()
    expect(wrapper.get('.modal-card [role="alert"]').text()).toContain('0 道相同题干')
    expect(wrapper.get('.modal-actions .btn-accent').element.disabled).toBe(true)
    await wrapper.get('.modal-card [role="alert"] button').trigger('click')
    expect(examsAPI.createQuestion).toHaveBeenCalledTimes(1)
    await wrapper.get('.modal-actions .btn-accent').trigger('click')
    await flushPromises()
    expect(examsAPI.createQuestion).toHaveBeenCalledTimes(2)
    wrapper.unmount()
  })
})
