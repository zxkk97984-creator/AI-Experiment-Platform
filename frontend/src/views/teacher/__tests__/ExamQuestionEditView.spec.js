/**
 * E03/E04 试卷编辑：
 * - 编辑目录侧栏 + 试卷主区 + 设置/发布检查；保存草稿与核对发布分开；发布失败保留输入并重读生效版本。
 * - 选择题/判断题/填空题单层 TeacherDialog；编程题整页编辑；题型切换保留草稿；删除用确认弹窗而非裸 confirm。
 * - 保留既有 CSV 名单导入、补考关联/书簿绑定、返回导航、CSV 回读错误与迟到响应保护。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

const navigation = vi.hoisted(() => ({ route: { params: { id: '8' }, query: {}, meta: { role: 'teacher' } }, push: vi.fn() }))

vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal()),
  useRoute: () => navigation.route,
  useRouter: () => ({ push: navigation.push }),
}))
vi.mock('../../../api/exams.js', () => ({
  examsAPI: {
    importAudienceStudents: vi.fn(), get: vi.fn(), getQuestions: vi.fn(), createQuestion: vi.fn(), updateQuestion: vi.fn(), deleteQuestion: vi.fn(), update: vi.fn(), makeupCandidates: vi.fn(),
  },
}))
// The real child panels fetch their options on mount. Keep those requests
// inside this fixture so a late HTTP error cannot navigate after unmount.
vi.mock('../../../api/gradingVersions.js', () => ({
  gradingVersionsAPI: {
    list: vi.fn(async () => ({ data: { items: [] } })),
    preflight: vi.fn(async () => ({ data: { ready: false, steps: [] } })),
  },
}))
vi.mock('../../../api/offerings.js', () => ({
  offeringsAPI: {
    options: vi.fn(async () => ({ data: { items: [{ id: 109, course_id: 101 }] } })),
    students: vi.fn(async () => ({ data: { items: [] } })),
  },
}))

import { examsAPI } from '../../../api/exams.js'
import { gradingVersionsAPI } from '../../../api/gradingVersions.js'
import { gradebookAPI } from '../../../api/gradebook.js'
import { offeringsAPI } from '../../../api/offerings.js'
import { useAppStore } from '../../../stores/app.js'
import { fromTeachingLocal } from '../../../utils/teacherTime.js'
import ExamQuestionEditView from '../ExamQuestionEditView.vue'

enableAutoUnmount(afterEach)

function mountEditor(extraStubs = {}) {
  return mount(ExamQuestionEditView, {
    attachTo: document.body,
    global: { stubs: { AppLayout: { template: '<main><slot /></main>' }, Teleport: true, ...extraStubs } },
  })
}
const singleQuestion = (overrides = {}) => ({
  id: 1, prompt: 'Q', question_type: 'single_choice', options: { A: '1', B: '2' }, correct_answer: { correct: ['A'] }, points: 10, order_index: 0, ...overrides,
})
const draftExam = (overrides = {}) => ({
  id: 8, title: '考试', status: 'draft', whitelist_student_ids: [1], excluded_student_ids: [],
  start_at: '2027-01-01T08:00:00Z', end_at: '2027-01-01T09:00:00Z', duration_minutes: 60, ...overrides,
})
async function openNewTrueFalse(wrapper, prompt = '题目草稿') {
  await wrapper.get('.add-question').trigger('click')
  await nextTick()
  await wrapper.get('.modal-body select').setValue('true_false')
  await nextTick()
  await wrapper.get('.modal-body textarea[placeholder="输入题目内容"]').setValue(prompt)
  await nextTick()
}
describe('ExamQuestionEditView（E03/E04）', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.resetAllMocks()
    sessionStorage.clear()
    navigation.route = { params: { id: '8' }, query: {}, meta: { role: 'teacher' } }
    examsAPI.get.mockResolvedValue({ data: { id: 8, title: '期中考试', status: 'draft' } })
    examsAPI.getQuestions.mockResolvedValue({ data: { items: [] } })
    examsAPI.createQuestion.mockResolvedValue({ data: { id: 91 } })
    examsAPI.updateQuestion.mockResolvedValue({ data: { id: 1 } })
    examsAPI.deleteQuestion.mockResolvedValue({})
    examsAPI.update.mockImplementation(async (_examId, payload) => ({ data: { id: 8, title: payload.title || '期中考试', status: payload.status || 'draft' } }))
  })
  afterEach(() => {
    sessionStorage.clear()
    document.body.innerHTML = ''
    document.body.style.overflow = ''
    if (typeof window !== 'undefined') window.__daiTeacherDirty = false
  })

  it('分值精度和正式计分一致，非法分值在发送前拦截', async () => {
    const wrapper = mountEditor()
    await flushPromises()
    await openNewTrueFalse(wrapper)
    for (const value of ['1.25', '0.04']) {
      await wrapper.get('#exam-question-points').setValue(value)
      await wrapper.get('.modal-actions-save').trigger('click')
      await flushPromises()
      expect(examsAPI.createQuestion).not.toHaveBeenCalled()
      expect(wrapper.get('[data-testid="question-points-error"]').text()).toContain('一位小数')
    }
    await wrapper.get('#exam-question-points').setValue('1.2')
    await wrapper.get('.modal-actions-save').trigger('click')
    await flushPromises()
    expect(examsAPI.createQuestion).toHaveBeenCalledWith(expect.anything(), expect.objectContaining({ points: 1.2 }))
  })

  describe('CSV 名单导入（既有行为保留）', () => {
    async function openEditor() {
      examsAPI.get.mockResolvedValue({ data: draftExam() })
      examsAPI.getQuestions.mockResolvedValue({ data: { items: [singleQuestion()] } })
      const wrapper = mountEditor()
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

    it('部分成功保留跳过原因，同时保留手改标题，保存时不覆盖刚导入的学生', async () => {
      const wrapper = await openEditor()
      await wrapper.get('#exam-title').setValue('未保存标题')
      examsAPI.importAudienceStudents.mockResolvedValueOnce({ data: {
        created: 1, updated: 1, skipped: 2, errors: [{ row: 3, message: '学生不在本班' }],
      } })
      examsAPI.get.mockResolvedValue({ data: { ...draftExam(), whitelist_student_ids: [1, 3] } })
      await upload(wrapper)
      expect(useAppStore().toastType).toBe('warning')
      expect(wrapper.text()).toContain('跳过 2')
      expect(wrapper.text()).toContain('第 3 行')
      expect(wrapper.text()).toContain('学生不在本班')
      expect(wrapper.text()).toContain('学生 #3')
      expect(wrapper.find('.unsaved-hint').exists()).toBe(true)
      await wrapper.get('.save-settings').trigger('click')
      await flushPromises()
      expect(examsAPI.update).toHaveBeenCalledWith('8', expect.objectContaining({
        title: '未保存标题', whitelist_student_ids: [1, 3],
      }))
    })

    it('名单已写入并回读后无需再次保存，随后手动移除学生仍提示未保存', async () => {
      const wrapper = await openEditor()
      examsAPI.importAudienceStudents.mockResolvedValueOnce({ data: { created: 1 } })
      examsAPI.get.mockResolvedValueOnce({ data: draftExam({ whitelist_student_ids: [1, 3] }) })
      await upload(wrapper)
      expect(wrapper.text()).toContain('学生 #3')
      expect(wrapper.find('.unsaved-hint').exists()).toBe(false)
      await wrapper.get('.student-tag button').trigger('click')
      expect(wrapper.find('.unsaved-hint').exists()).toBe(true)
    })

    for (const skipped of [0, 2]) it(`没有有效行（跳过 ${skipped} 行）不报成功、不刷新编辑器`, async () => {
      const wrapper = await openEditor()
      examsAPI.importAudienceStudents.mockResolvedValueOnce({ data: { created: 0, updated: 0, skipped, errors: [] } })
      await upload(wrapper)
      expect(useAppStore().toastType).toBe('warning')
      expect(wrapper.text()).toContain('未导入')
      expect(examsAPI.get).toHaveBeenCalledTimes(1)
      expect(examsAPI.getQuestions).toHaveBeenCalledTimes(1)
      expect(wrapper.get('.save-settings').element.disabled).toBe(false)
    })

    it('提交和回读期间禁用并发保存；回读出错只重取名单，不重发 CSV', async () => {
      const wrapper = await openEditor()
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
      examsAPI.get.mockResolvedValue({ data: { ...draftExam(), excluded_student_ids: [4] } })
      await wrapper.get('.audience-picker [role="alert"] button').trigger('click')
      await flushPromises()
      expect(examsAPI.importAudienceStudents).toHaveBeenCalledTimes(1)
      expect(wrapper.get('.save-settings').element.disabled).toBe(false)
      await wrapper.get('.save-settings').trigger('click')
      await flushPromises()
      expect(examsAPI.update.mock.calls.at(-1)[1].excluded_student_ids).toEqual([4])
    })

    it('手动改动名单后先保存，避免 CSV 回读冲掉未保存的移除', async () => {
      const wrapper = await openEditor()
      await wrapper.get('.student-tag button').trigger('click')
      expect(wrapper.get('#audience-csv-exam-8-exclude').element.disabled).toBe(true)
      expect(wrapper.text()).toContain('请先保存')
      expect(wrapper.get('.save-settings').element.disabled).toBe(false)
    })

    it('上传途中断网先回读确认名单，不把未知结果当作导入成功或自动重传', async () => {
      const wrapper = await openEditor()
      examsAPI.importAudienceStudents.mockRejectedValueOnce(new Error('timeout'))
      examsAPI.get.mockResolvedValueOnce({ data: { ...draftExam(), whitelist_student_ids: [1, 3] } })
      await upload(wrapper)
      expect(wrapper.text()).toContain('无法确认')
      expect(wrapper.text()).toContain('学生 #3')
      expect(examsAPI.importAudienceStudents).toHaveBeenCalledTimes(1)
      expect(wrapper.get('.save-settings').element.disabled).toBe(false)
    })

    it('服务端拒绝时展示具体原因并允许重新导入', async () => {
      const wrapper = await openEditor()
      examsAPI.importAudienceStudents.mockRejectedValueOnce({ response: { status: 422, data: { detail: { message: 'CSV 超出限制' } } } })
      await upload(wrapper)
      expect(wrapper.get('.audience-picker [role="alert"]').text()).toContain('CSV 超出限制')
      expect(wrapper.get('#audience-csv-exam-8-include').element.disabled).toBe(false)
      expect(examsAPI.get).toHaveBeenCalledTimes(1)
    })
  })

  it('E03 布局：标题/返回/编辑目录侧栏/双栏工作区，乱序复选不逐字换行，公开策略用两个下拉框', async () => {
    examsAPI.get.mockResolvedValue({ data: draftExam({ title: '单元随测 · 函数边界', exam_kind: 'quiz' }) })
    examsAPI.getQuestions.mockResolvedValue({ data: { items: [singleQuestion()] } })
    const wrapper = mountEditor()
    await flushPromises()
    expect(wrapper.get('h1').text()).toBe('单元随测 · 函数边界')
    expect(wrapper.find('.exam-editor-nav').exists()).toBe(true)
    expect(wrapper.find('.exam-editor-nav').text()).toContain('试卷内容')
    expect(wrapper.find('.exam-editor-nav').text()).toContain('发布检查')
    expect(wrapper.find('.editor-frame').exists()).toBe(true)
    expect(wrapper.find('.question-workspace').exists()).toBe(true)
    expect(wrapper.find('.control-rail').exists()).toBe(true)
    expect(wrapper.findAll('.visibility-block input[type="checkbox"]')).toHaveLength(0)
    expect(wrapper.find('.question-row').text()).toContain('Q')
    expect(wrapper.findAll('.question-row .exam-row-action').map(node => node.text())).toContain('编辑')
    // 乱序复选框是横向 inline，不因 flex 列布局而逐字换行（CSS 类保证 nowrap）
    expect(wrapper.findAll('.order-toggles .toggle')).toHaveLength(2)
    expect(wrapper.get('.order-toggles').classes()).toContain('order-toggles')
    await wrapper.get('#score-visibility').setValue('after_grading')
    await wrapper.get('#review-visibility').setValue('questions_and_answers')
    await wrapper.get('.save-settings').trigger('click')
    await flushPromises()
    expect(examsAPI.update).toHaveBeenCalledWith('8', expect.objectContaining({
      show_score_after_grading: true,
      show_questions_after_review: true,
      show_answers_after_review: true,
    }))
    expect(examsAPI.update.mock.calls[0][1]).not.toHaveProperty('status')
    expect(useAppStore().toastType).toBe('success')
    wrapper.unmount()
  })

  it.each(['midterm', 'final'])('发布检查全部通过后才可核对并确认发布（%s），草稿保存不会发布', async kind => {
    examsAPI.get.mockResolvedValue({ data: { ...draftExam(), title: '考核', exam_kind: kind } })
    examsAPI.getQuestions.mockResolvedValue({ data: { items: [singleQuestion()] } })
    const wrapper = mountEditor()
    await flushPromises()
    // 保存草稿：不打开发布弹窗也不发送 published
    await wrapper.get('.save-settings').trigger('click')
    await flushPromises()
    expect(examsAPI.update).toHaveBeenLastCalledWith('8', expect.not.objectContaining({ status: 'published' }))
    expect(wrapper.find('.publish-dialog').exists()).toBe(false)
    // 核对发布范围 → 单层确认弹窗 → 确认发布
    expect(wrapper.get('.publish-button').element.disabled).toBe(false)
    await wrapper.get('.publish-button').trigger('click')
    await nextTick()
    expect(wrapper.get('[data-testid="confirm-publish"]').text()).toContain('确认发布考试')
    expect(wrapper.findAll('.ta-dialog')).toHaveLength(1)
    await wrapper.get('[data-testid="confirm-publish"]').trigger('click')
    await flushPromises()
    const payload = examsAPI.update.mock.calls.at(-1)[1]
    expect(payload).toMatchObject({ status: 'published', gradebook_binding: { enabled: true, category_key: kind } })
    expect(wrapper.find('.publish-dialog').exists()).toBe(false)
    expect(useAppStore().toastType).toBe('success')
    wrapper.unmount()
  })

  it.each(['other', 'empty'])('发布检查有阻塞时不能进入发布确认（%s）', async kind => {
    examsAPI.get.mockResolvedValue({ data: { ...draftExam(), title: '考核', exam_kind: kind === 'empty' ? 'midterm' : kind } })
    if (kind !== 'empty') examsAPI.getQuestions.mockResolvedValue({ data: { items: [singleQuestion()] } })
    const wrapper = mountEditor()
    await flushPromises()
    const button = wrapper.get('.publish-button')
    expect(button.element.disabled).toBe(true)
    await button.trigger('click')
    await nextTick()
    expect(wrapper.find('.publish-dialog').exists()).toBe(false)
    expect(examsAPI.update).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('发布失败停止发布：保留未保存输入与阻塞原因，重新读取生效版本，可在弹窗内重试', async () => {
    examsAPI.get.mockResolvedValue({ data: { ...draftExam(), title: '原考试', exam_kind: 'midterm' } })
    examsAPI.getQuestions.mockResolvedValue({ data: { items: [singleQuestion()] } })
    examsAPI.update
      .mockImplementationOnce(async (_id, payload) => ({ data: { id: 8, title: payload.title, status: 'draft' } }))
      .mockRejectedValueOnce({ response: { status: 422, data: { detail: { message: '题目校验失败：第 1 题标准答案无效' } } } })
      .mockImplementationOnce(async (_id, payload) => ({ data: { id: 8, title: payload.title, status: 'published' } }))
    const wrapper = mountEditor()
    await flushPromises()
    await wrapper.get('#exam-title').setValue('保存一次')
    await wrapper.get('.save-settings').trigger('click')
    await flushPromises()
    expect(examsAPI.update).toHaveBeenNthCalledWith(1, '8', expect.objectContaining({ title: '保存一次' }))
    expect(examsAPI.update.mock.calls[0][1]).not.toHaveProperty('status')
    const readsBeforePublish = examsAPI.get.mock.calls.length
    // 发布前又改了标题（未单独保存）：发布确认提示会同时保存这些设置
    await wrapper.get('#exam-title').setValue('发布前未保存标题')
    expect(wrapper.text()).toContain('有尚未保存的考试设置更改')
    await wrapper.get('.publish-button').trigger('click')
    await nextTick()
    expect(wrapper.get('.publish-dialog').text()).toContain('将同时保存你尚未保存的考试设置更改')
    await wrapper.get('[data-testid="confirm-publish"]').trigger('click')
    await flushPromises()
    expect(examsAPI.update).toHaveBeenNthCalledWith(2, '8', expect.objectContaining({ status: 'published', title: '发布前未保存标题' }))
    // 失败后：弹窗保留、错误原因常驻、本地输入未丢、重新读取当前生效版本
    expect(wrapper.get('.publish-error').text()).toContain('题目校验失败：第 1 题标准答案无效')
    expect(wrapper.find('.publish-dialog').exists()).toBe(true)
    expect(wrapper.get('#exam-title').element.value).toBe('发布前未保存标题')
    expect(examsAPI.get.mock.calls.length).toBeGreaterThan(readsBeforePublish)
    expect(wrapper.get('[data-testid="confirm-publish"]').element.disabled).toBe(false)
    await wrapper.get('[data-testid="confirm-publish"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('.publish-dialog').exists()).toBe(false)
    expect(examsAPI.update.mock.calls.at(-1)[1]).toMatchObject({ status: 'published', title: '发布前未保存标题' })
    expect(useAppStore().toastType).toBe('success')
    wrapper.unmount()
  })

  it('保存设置失败时保留本地输入并提示错误；已发布考试显示取消发布入口', async () => {
    examsAPI.get.mockResolvedValue({ data: { ...draftExam(), title: '原标题' } })
    examsAPI.update.mockRejectedValueOnce({ response: { status: 422, data: { detail: { message: '保存失败原因' } } } })
    const wrapper = mountEditor()
    await flushPromises()
    await wrapper.get('#exam-title').setValue('仍然保留的标题')
    await wrapper.get('.save-settings').trigger('click')
    await flushPromises()
    expect(useAppStore().toastType).toBe('error')
    expect(wrapper.get('#exam-title').element.value).toBe('仍然保留的标题')
    expect(wrapper.text()).toContain('有尚未保存的考试设置更改')
    wrapper.unmount()

    examsAPI.get.mockResolvedValue({ data: { ...draftExam({ title: '已发布考试' }), status: 'published' } })
    const published = mountEditor()
    await flushPromises()
    expect(published.findAll('button').some(node => node.text() === '取消发布后编辑')).toBe(true)
    expect(published.find('.publish-button').exists()).toBe(false)
    published.unmount()
  })

  it('日期只在真正修改时回写；教学时区显示 UTC 考试时间，未改日期不会误提交', async () => {
    examsAPI.get.mockResolvedValue({ data: {
      id: 8, title: '期中考试', status: 'draft',
      start_at: '2026-12-31T15:15:40', end_at: '2026-12-31T17:15:30Z',
    } })
    const wrapper = mountEditor()
    await flushPromises()
    expect(wrapper.get('#exam-start').element.value).toBe('2026-12-31 23:15')
    expect(wrapper.get('#exam-end').element.value).toBe('2027-01-01 01:15')
    const endInput = wrapper.get('#exam-end')
    await endInput.setValue('2027-01-02 01:30')
    await endInput.trigger('keydown', { key: 'Enter' })
    await nextTick()
    await wrapper.get('.save-settings').trigger('click')
    await flushPromises()
    const payload = examsAPI.update.mock.calls[0][1]
    expect(payload).not.toHaveProperty('start_at')
    expect(payload.end_at).toBe(fromTeachingLocal('2027-01-02 01:30', 'Asia/Shanghai'))
    wrapper.unmount()
  })

  it('保留补考关联与总评绑定：隐藏其他补考已占用的正考，保留自己原有的关联', async () => {
    const options = vi.spyOn(gradebookAPI, 'bindingOptions').mockResolvedValue({ data: { exams: [
      { id: 5, title: '空闲正考', has_makeup: false },
      { id: 6, title: '其他补考的正考', has_makeup: true },
      { id: 7, title: '已关联正考', has_makeup: true },
    ] } })
    examsAPI.get.mockResolvedValue({ data: {
      id: 8, title: '补考', course_id: 1, offering_id: 9, status: 'draft', makeup_for_id: 7,
    } })
    const wrapper = mountEditor({ TaskAudiencePicker: true, GradebookBindingField: true })
    await flushPromises()
    const select = wrapper.get('.publish-panel select')
    const ids = select.findAll('option').slice(1).map(option => Number(option.element.value))
    expect(ids).toEqual([5, 7])
    expect(select.element.value).toBe('7')
    options.mockRestore()
    wrapper.unmount()
  })

  it('返回入口兼容管理员/教师与课程资料来源；加载失败仍可返回', async () => {
    navigation.route = { params: { id: '8' }, query: { from: 'materials', course_id: '999', offering_id: '999' }, meta: { role: 'admin' } }
    const binding = vi.spyOn(gradebookAPI, 'bindingOptions').mockResolvedValue({ data: { exams: [] } })
    examsAPI.get.mockResolvedValue({ data: { id: 8, title: '期中考试', status: 'draft', course_id: 101, offering_id: 109 } })
    let wrapper = mountEditor()
    await flushPromises()
    expect(wrapper.get('.back-btn').text()).toContain('返回课程资料')
    await wrapper.get('.back-btn').trigger('click')
    expect(navigation.push).toHaveBeenCalledWith({ path: '/admin/materials', query: { course_id: '101', offering_id: '109' } })
    wrapper.unmount()
    binding.mockRestore()

    for (const [role, query, destination, label] of [
      ['admin', {}, '/admin/exams', '返回考试列表'],
      ['admin', { from: 'offerings' }, '/admin/offerings', '返回授课安排'],
      ['admin', { from: 'exams', return_tab: 'upcoming', return_page: '2', return_q: '期末' }, { path: '/admin/exams', query: { tab: 'upcoming', page: '2', q: '期末' } }, '返回考试列表'],
      ['teacher', {}, '/teacher/exams', '返回考试列表'],
      ['teacher', { from: 'exams', return_tab: 'draft', return_page: '2', offering_id: '184' }, { path: '/teacher/exams', query: { tab: 'draft', page: '2', offering_id: '184' } }, '返回考试列表'],
    ]) {
      navigation.route = { params: { id: '8' }, query, meta: { role } }
      examsAPI.get.mockRejectedValueOnce(new Error('unavailable'))
      wrapper = mountEditor()
      await flushPromises()
      expect(wrapper.get('.back-btn').text()).toContain(label)
      await wrapper.get('.back-btn').trigger('click')
      expect(navigation.push).toHaveBeenLastCalledWith(destination)
      wrapper.unmount()
    }

    // 从 A01 工作台行内进入：返回工作台时带回当前教学班
    const binding2 = vi.spyOn(gradebookAPI, 'bindingOptions').mockResolvedValue({ data: { exams: [] } })
    navigation.route = { params: { id: '8' }, query: { from: 'dashboard', offering_id: '109' }, meta: { role: 'teacher' } }
    examsAPI.get.mockResolvedValueOnce({ data: { id: 8, title: '期中考试', status: 'draft', offering_id: 109 } })
    wrapper = mountEditor()
    await flushPromises()
    expect(wrapper.get('.back-btn').text()).toContain('返回工作台')
    await wrapper.get('.back-btn').trigger('click')
    expect(navigation.push).toHaveBeenLastCalledWith({ path: '/teacher', query: { offering_id: '109' } })
    wrapper.unmount()
    binding2.mockRestore()
  })

  it('E04 新增非编程题使用单层 TeacherDialog；题型切换保留题干、选项与判断题草稿；判断题标准答案为键盘可操作的原生单选', async () => {
    const wrapper = mountEditor()
    await flushPromises()
    await wrapper.get('.add-question').trigger('click')
    await nextTick()
    expect(wrapper.get('.ta-dialog h2').text()).toBe('新增试题')
    expect(wrapper.findAll('.ta-dialog')).toHaveLength(1)
    await wrapper.get('.modal-body textarea[placeholder="输入题目内容"]').setValue('共享题干')
    await wrapper.findAll('.modal-body input[aria-label="选项内容"]')[0].setValue('甲')
    await flushPromises()
    await wrapper.findAll('.modal-body input[aria-label="选项内容"]')[1].setValue('乙')
    await flushPromises()
    expect(wrapper.findAll('.modal-body input[type="radio"]').length).toBeGreaterThanOrEqual(2)

    await wrapper.get('.modal-body select').setValue('true_false')
    await nextTick()
    const trueRadio = wrapper.get('[data-testid="tf-true"]')
    const falseRadio = wrapper.get('[data-testid="tf-false"]')
    expect(trueRadio.attributes('type')).toBe('radio')
    expect(falseRadio.attributes('type')).toBe('radio')
    expect(trueRadio.attributes('name')).toBe(falseRadio.attributes('name'))
    expect(wrapper.get('[role="radiogroup"]').exists()).toBe(true)
    await falseRadio.setValue(true)
    expect(wrapper.get('[data-testid="tf-false"]').element.checked).toBe(true)
    expect(wrapper.get('[data-testid="tf-true"]').element.checked).toBe(false)

    // 切到多选题再切回：共享题干与选项草稿仍在
    await wrapper.get('.modal-body select').setValue('multi_choice')
    await nextTick()
    expect(wrapper.get('.modal-body textarea[placeholder="输入题目内容"]').element.value).toBe('共享题干')
    const restored = wrapper.findAll('.modal-body input[aria-label="选项内容"]').map(node => node.element.value)
    expect(restored).toEqual(['甲', '乙'])
    // 再切回判断题：选中的「错误（F）」草稿仍在
    await wrapper.get('.modal-body select').setValue('true_false')
    await nextTick()
    expect(wrapper.get('[data-testid="tf-false"]').element.checked).toBe(true)
    expect(wrapper.get('.modal-body textarea[placeholder="输入题目内容"]').element.value).toBe('共享题干')
    // 切到填空题再回判断题也不丢草稿
    await wrapper.get('.modal-body select').setValue('fill_blank')
    await nextTick()
    expect(wrapper.get('.modal-body').text()).toContain('填空')
    await wrapper.get('.modal-body select').setValue('true_false')
    await nextTick()
    expect(wrapper.get('[data-testid="tf-false"]').element.checked).toBe(true)
    wrapper.unmount()
  })

  it('E04 新建编程题默认 active，切换到编程题进入整页编辑，首次保存后原地解锁 AI 配置', async () => {
    const wrapper = mountEditor({
      QeTestCases: { template: '<div data-testid="test-cases">测试用例编辑器</div>' },
      AIQuestionConfig: { props: ['questionId'], template: '<div data-testid="ai-config">AI {{ questionId }}</div>' },
    })
    await flushPromises()
    await wrapper.get('.add-question').trigger('click')
    await nextTick()
    await wrapper.get('.modal-body textarea[placeholder="输入题目内容"]').setValue('编写求和函数')
    await wrapper.get('.modal-body select').setValue('code')
    await nextTick()
    // 编程题不使用弹窗，整页编辑
    expect(wrapper.find('.ta-dialog').exists()).toBe(false)
    expect(wrapper.find('.code-editor-page').exists()).toBe(true)
    expect(wrapper.find('.exam-editor-nav').exists()).toBe(false)
    expect(wrapper.get('#exam-question-prompt-page').element.value).toBe('编写求和函数')
    expect(wrapper.text()).toContain('先保存基础信息')
    expect(wrapper.find('[data-testid="test-cases"]').exists()).toBe(true)
    const saveButton = wrapper.findAll('button').find(node => node.text() === '保存并继续配置')
    expect(saveButton).toBeTruthy()
    await saveButton.trigger('click')
    await flushPromises()
    expect(examsAPI.createQuestion).toHaveBeenCalledWith('8', expect.objectContaining({
      question_type: 'code', grading_mode: 'active', prompt: '编写求和函数',
    }))
    expect(wrapper.find('[data-testid="ai-config"]').text()).toContain('91')
    expect(gradingVersionsAPI.list).toHaveBeenCalledWith(91, 'exam')
    expect(wrapper.find('.code-editor-page').exists()).toBe(true)
    expect(wrapper.find('.ta-dialog').exists()).toBe(false)
    expect(wrapper.findAll('button').some(node => node.text() === '保存基础信息')).toBe(true)
    wrapper.unmount()
  })

  it('新建题迟到响应：双击只新增一次；保存中字段禁用且不能关闭；完成后关闭弹窗并刷新', async () => {
    let finish
    examsAPI.createQuestion.mockImplementation(() => new Promise(resolve => { finish = resolve }))
    const wrapper = mountEditor()
    await flushPromises()
    await openNewTrueFalse(wrapper)
    const button = () => wrapper.get('.ta-dialog-foot .save-question')
    button().element.click()
    await nextTick()
    button().element.click()
    await nextTick()
    expect(examsAPI.createQuestion).toHaveBeenCalledTimes(1)
    expect(button().attributes('disabled')).toBeDefined()
    expect(wrapper.get('.ta-dialog-close').element.disabled).toBe(true)
    expect(wrapper.get('.modal-body #exam-question-prompt').element.disabled).toBe(true)
    expect(wrapper.get('.modal-body').attributes('inert')).toBeDefined()
    await wrapper.get('.ta-dialog-close').trigger('click')
    await nextTick()
    expect(wrapper.find('.ta-dialog').exists()).toBe(true)
    finish({ data: { id: 41 } })
    await flushPromises()
    expect(wrapper.find('.ta-dialog').exists()).toBe(false)
    expect(examsAPI.getQuestions.mock.calls.length).toBeGreaterThanOrEqual(2)
    wrapper.unmount()
  })

  it('明确的校验失败后保留输入并允许修正重试', async () => {
    examsAPI.createQuestion.mockRejectedValueOnce({ response: { status: 422, data: { detail: { message: '校验失败' } } } })
    const wrapper = mountEditor()
    await flushPromises()
    await openNewTrueFalse(wrapper)
    await wrapper.get('.ta-dialog-foot .save-question').trigger('click')
    await flushPromises()
    expect(wrapper.find('.ta-dialog').exists()).toBe(true)
    expect(wrapper.get('.modal-body textarea').element.value).toBe('题目草稿')
    expect(wrapper.get('.question-error').text()).toContain('校验失败')
    expect(wrapper.get('.ta-dialog-foot .save-question').element.disabled).toBe(false)
    await wrapper.get('.ta-dialog-foot .save-question').trigger('click')
    await flushPromises()
    expect(examsAPI.createQuestion).toHaveBeenCalledTimes(2)
    expect(wrapper.find('.ta-dialog').exists()).toBe(false)
    wrapper.unmount()
  })

  it('新建请求结果不明时先重新读取列表，提示同题干但不自动关联或重发；关闭前遵守未保存草稿保护', async () => {
    const wrapper = mountEditor()
    await flushPromises()
    await openNewTrueFalse(wrapper)
    examsAPI.createQuestion.mockRejectedValueOnce(new Error('response lost'))
    examsAPI.getQuestions.mockResolvedValueOnce({ data: { items: [{ id: 91, question_type: 'true_false', prompt: '题目草稿', points: 1 }] } })
    await wrapper.get('.ta-dialog-foot .save-question').trigger('click')
    await flushPromises()
    expect(wrapper.get('.ta-dialog .creation-check').text()).toContain('1 道相同题干')
    expect(wrapper.get('.ta-dialog-foot .save-question').attributes('disabled')).toBeDefined()
    await wrapper.vm.save()
    expect(examsAPI.createQuestion).toHaveBeenCalledTimes(1)
    expect(examsAPI.updateQuestion).not.toHaveBeenCalled()
    expect(wrapper.get('.ta-dialog h2').text()).toBe('新增试题')
    // X 关闭有未保存修改：不静默丢弃，显示继续编辑/放弃修改
    await wrapper.get('.ta-dialog-close').trigger('click')
    await nextTick()
    expect(wrapper.find('.ta-dialog').exists()).toBe(true)
    expect(wrapper.get('[data-testid="discard-question"]').text()).toBe('放弃修改')
    await wrapper.get('[data-testid="discard-question"]').trigger('click')
    await nextTick()
    expect(wrapper.find('.ta-dialog').exists()).toBe(false)
    expect(wrapper.text()).toContain('题目草稿')
    wrapper.unmount()
  })

  it('服务异常且核对失败时保留表单，重查完成后仍需明确确认再保存', async () => {
    const wrapper = mountEditor()
    await flushPromises()
    await openNewTrueFalse(wrapper)
    examsAPI.createQuestion.mockRejectedValueOnce({ response: { status: 503 } })
    examsAPI.getQuestions.mockRejectedValueOnce(new Error('unavailable'))
    await wrapper.get('.ta-dialog-foot .save-question').trigger('click')
    await flushPromises()
    expect(wrapper.get('.modal-body textarea').element.value).toBe('题目草稿')
    expect(wrapper.get('.ta-dialog .creation-check').text()).toContain('暂时无法读取试题列表')
    await wrapper.get('.ta-dialog .creation-check button').trigger('click')
    await flushPromises()
    expect(wrapper.get('.ta-dialog .creation-check').text()).toContain('0 道相同题干')
    expect(wrapper.get('.ta-dialog-foot .save-question').attributes('disabled')).toBeDefined()
    await wrapper.get('.ta-dialog .creation-check button').trigger('click')
    await flushPromises()
    expect(wrapper.find('.creation-check').exists()).toBe(false)
    expect(examsAPI.createQuestion).toHaveBeenCalledTimes(1)
    await wrapper.get('.ta-dialog-foot .save-question').trigger('click')
    await flushPromises()
    expect(examsAPI.createQuestion).toHaveBeenCalledTimes(2)
    expect(wrapper.find('.ta-dialog').exists()).toBe(false)
    wrapper.unmount()
  })

  it('E04 删除题目使用单层 TeacherDialog（默认焦点取消，无 window.confirm），取消不删除、确认后删除并刷新', async () => {
    examsAPI.get.mockResolvedValue({ data: draftExam() })
    examsAPI.getQuestions.mockResolvedValue({ data: { items: [singleQuestion({ prompt: '要删除的题目' })] } })
    const confirmSpy = vi.spyOn(window, 'confirm').mockImplementation(() => { throw new Error('不能使用 window.confirm') })
    const wrapper = mountEditor()
    await flushPromises()
    const menuTrigger = wrapper.get('button[aria-label="第 1 题更多操作"]')
    menuTrigger.element.click()
    await nextTick()
    const deleteItem = wrapper.findAll('[role="menuitem"]').find(node => node.text().includes('删除题目'))
    expect(deleteItem).toBeTruthy()
    deleteItem.element.click()
    await nextTick()
    await flushPromises()
    let dialog = wrapper.get('.ta-dialog')
    expect(dialog.get('h2').text()).toBe('删除这道题目？')
    expect(dialog.text()).toContain('要删除的题目')
    expect(dialog.text()).toContain('不可恢复')
    expect(document.activeElement).toBe(dialog.get('[data-cancel]').element)
    await dialog.get('[data-cancel]').trigger('click')
    await nextTick()
    expect(wrapper.find('.ta-dialog').exists()).toBe(false)
    expect(examsAPI.deleteQuestion).not.toHaveBeenCalled()
    // 再次打开并确认
    wrapper.get('button[aria-label="第 1 题更多操作"]').element.click()
    await nextTick()
    wrapper.findAll('[role="menuitem"]').find(node => node.text().includes('删除题目')).element.click()
    await nextTick()
    examsAPI.deleteQuestion.mockRejectedValueOnce({ response: { status: 409, data: { detail: { message: '已有学生作答，不能删除' } } } })
    await wrapper.get('[data-testid="confirm-delete"]').trigger('click')
    await flushPromises()
    dialog = wrapper.get('.ta-dialog')
    expect(dialog.get('.delete-error').text()).toContain('已有学生作答，不能删除')
    examsAPI.deleteQuestion.mockResolvedValueOnce({})
    await wrapper.get('[data-testid="confirm-delete"]').trigger('click')
    await flushPromises()
    expect(examsAPI.deleteQuestion).toHaveBeenLastCalledWith('8', 1)
    expect(wrapper.find('.ta-dialog').exists()).toBe(false)
    expect(confirmSpy).not.toHaveBeenCalled()
    confirmSpy.mockRestore()
    wrapper.unmount()
  })

  it('未保存试题弹窗通过取消/遮罩关闭时先提示，继续编辑保留输入；无未保存修改时可直接关闭', async () => {
    const wrapper = mountEditor()
    await flushPromises()
    await wrapper.get('.add-question').trigger('click')
    await nextTick()
    await wrapper.get('.modal-body textarea[placeholder="输入题目内容"]').setValue('尚未保存的题干')
    await wrapper.get('.ta-dialog-foot .ta-btn-ghost').trigger('click')
    await nextTick()
    expect(wrapper.find('.ta-dialog').exists()).toBe(true)
    expect(wrapper.get('[data-testid="discard-question"]').exists()).toBe(true)
    await wrapper.findAll('.ta-dialog-foot button').find(node => node.text() === '继续编辑').trigger('click')
    await nextTick()
    expect(wrapper.get('.modal-body textarea').element.value).toBe('尚未保存的题干')
    expect(wrapper.find('[data-testid="discard-question"]').exists()).toBe(false)
    await wrapper.get('.ta-dialog-foot .ta-btn-ghost').trigger('click')
    await nextTick()
    await wrapper.get('[data-testid="discard-question"]').trigger('click')
    await nextTick()
    expect(wrapper.find('.ta-dialog').exists()).toBe(false)
    // 未输入任何内容直接取消：不提示，立即关闭
    await wrapper.get('.add-question').trigger('click')
    await nextTick()
    await wrapper.get('.ta-dialog-foot .ta-btn-ghost').trigger('click')
    await nextTick()
    expect(wrapper.find('.ta-dialog').exists()).toBe(false)
    wrapper.unmount()
  })

  it.each(['admin', 'teacher'])('T02/A01：%s 已发布考试的名单延迟加载不会抹掉刚改的公开策略', async (role) => {
    navigation.route.meta.role = role
    const exam = draftExam({ status: 'published', course_id: 101, offering_id: 109, audience_mode: 'selected_classes', audience_class_ids: [1] })
    examsAPI.get.mockResolvedValue({ data: exam })
    const binding = vi.spyOn(gradebookAPI, 'bindingOptions').mockResolvedValue({ data: { exams: [] } })
    let resolveStudents
    offeringsAPI.students.mockReturnValueOnce(new Promise(resolve => { resolveStudents = resolve }))
    const wrapper = mountEditor()
    await flushPromises()
    expect(offeringsAPI.students).toHaveBeenCalledWith(109)
    expect(window.__daiTeacherDirty).toBe(false)
    await wrapper.get('#score-visibility').setValue('after_grading')
    expect(window.__daiTeacherDirty).toBe(true)
    resolveStudents({ data: { items: [] } })
    await flushPromises()
    expect(window.__daiTeacherDirty).toBe(true)
    expect(wrapper.find('.unsaved-hint').exists()).toBe(true)
    await wrapper.get('#score-visibility').setValue('hidden')
    expect(window.__daiTeacherDirty).toBe(false)
    await wrapper.get('#review-visibility').setValue('questions_only')
    await wrapper.get('.save-settings').trigger('click')
    await flushPromises()
    const payload = examsAPI.update.mock.calls[0][1]
    expect(payload.show_questions_after_review).toBe(true)
    expect(payload).not.toHaveProperty('audience_mode')
    expect(payload).not.toHaveProperty('whitelist_student_ids')
    binding.mockRestore()
  })

  it('T02：保存和回读期间的编辑不被旧响应覆盖，恢复到已提交版本才清除提示', async () => {
    examsAPI.get.mockResolvedValueOnce({ data: draftExam() })
    const wrapper = mountEditor()
    await flushPromises()
    let resolveSave, resolveRefresh
    examsAPI.update.mockReturnValueOnce(new Promise(resolve => { resolveSave = resolve }))
    examsAPI.get.mockReturnValueOnce(new Promise(resolve => { resolveRefresh = resolve }))
    await wrapper.get('#exam-title').setValue('已提交的标题')
    await wrapper.get('.save-settings').trigger('click')
    const saved = draftExam({ ...examsAPI.update.mock.calls[0][1] })
    await wrapper.get('#review-visibility').setValue('questions_and_answers')
    resolveSave({ data: saved })
    await flushPromises()
    expect(wrapper.get('#review-visibility').element.value).toBe('questions_and_answers')
    expect(window.__daiTeacherDirty).toBe(true)
    await wrapper.get('#exam-title').setValue('回读期间的新标题')
    resolveRefresh({ data: saved })
    await flushPromises()
    expect(wrapper.get('#exam-title').element.value).toBe('回读期间的新标题')
    expect(window.__daiTeacherDirty).toBe(true)
    await wrapper.get('#review-visibility').setValue('hidden')
    expect(window.__daiTeacherDirty).toBe(true)
    await wrapper.get('#exam-title').setValue('已提交的标题')
    expect(window.__daiTeacherDirty).toBe(false)
  })

  it('T02/A01：已发布与草稿考试在异步加载并规范化后初始干净，不误报未保存；修改后标脏，改回或保存后清除', async () => {
    const bindingSpy = vi.spyOn(gradebookAPI, 'bindingOptions').mockResolvedValue({
      data: {
        exams: [],
        bindings: [],
        categories: [{ key: 'custom_cat', title: '自定义分类' }],
      },
    })
    // 复现线上 405/430：已发布且带 offering_id、gradebook_columns 无绑定记录、时间含秒数
    examsAPI.get.mockResolvedValue({
      data: {
        id: 405, title: 'Python 与 AI 实验全流程 章节测验', status: 'published',
        exam_kind: 'quiz', timing_mode: 'unified', course_id: 118, offering_id: 184,
        duration_minutes: 45, start_at: '2026-12-25T14:15:38', end_at: '2026-12-26T14:15:38',
        audience_mode: 'all_enrolled', whitelist_student_ids: [], excluded_student_ids: [],
      },
    })
    const publishedWrapper = mountEditor()
    await flushPromises()
    await nextTick()
    await flushPromises()
    expect(publishedWrapper.find('.unsaved-hint').exists()).toBe(false)
    expect(window.__daiTeacherDirty).toBe(false)
    // 真实修改公开策略 -> 标脏；改回原值 -> 恢复干净
    await publishedWrapper.get('#score-visibility').setValue('after_grading')
    await nextTick()
    expect(publishedWrapper.find('.unsaved-hint').exists()).toBe(true)
    expect(window.__daiTeacherDirty).toBe(true)
    await publishedWrapper.get('#score-visibility').setValue('hidden')
    await nextTick()
    expect(publishedWrapper.find('.unsaved-hint').exists()).toBe(false)
    expect(window.__daiTeacherDirty).toBe(false)
    publishedWrapper.unmount()

    // 草稿带自定义成绩册分类：加载完成锁定基线后仍为干净；聚焦并失焦未改动日期不误标脏；编辑后保存清除脏状态
    examsAPI.get.mockResolvedValue({
      data: {
        id: 457, title: '测试考试（勿发布）', status: 'draft',
        exam_kind: 'quiz', timing_mode: 'unified', course_id: 118, offering_id: 184,
        duration_minutes: 60, start_at: '2026-12-30T02:00:38Z', end_at: '2026-12-30T03:00:38Z',
        audience_mode: 'all_enrolled', whitelist_student_ids: [], excluded_student_ids: [],
      },
    })
    const draftWrapper = mountEditor()
    await flushPromises()
    await nextTick()
    await flushPromises()
    expect(draftWrapper.find('.unsaved-hint').exists()).toBe(false)
    expect(window.__daiTeacherDirty).toBe(false)
    await draftWrapper.get('#exam-start').trigger('blur')
    await nextTick()
    expect(draftWrapper.find('.unsaved-hint').exists()).toBe(false)
    await draftWrapper.get('#exam-title').setValue('新标题')
    await nextTick()
    expect(draftWrapper.find('.unsaved-hint').exists()).toBe(true)
    await draftWrapper.get('.save-settings').trigger('click')
    await flushPromises()
    expect(draftWrapper.find('.unsaved-hint').exists()).toBe(false)
    expect(window.__daiTeacherDirty).toBe(false)
    draftWrapper.unmount()
    bindingSpy.mockRestore()
  })

  it('T05：新建空题目保存报错后，输入题干与完善选项立即清除对应错误且保留未解决错误', async () => {
    const wrapper = mountEditor()
    await flushPromises()
    await wrapper.get('.add-question').trigger('click')
    await nextTick()
    // 默认单选题，空题干 + 空选项 -> 点击保存触发完整校验
    await wrapper.get('.ta-dialog-foot .save-question').trigger('click')
    await nextTick()
    expect(examsAPI.createQuestion).not.toHaveBeenCalled()
    expect(wrapper.get('[data-testid="question-prompt-error"]').text()).toContain('请输入题目内容')
    expect(wrapper.get('[data-testid="question-choice-error"]').text()).toContain('选项内容不能为空')
    expect(wrapper.get('.question-error').text()).toContain('请输入题目内容')

    // 输入题干 -> 题干错误立即消失，底部不再残留「请输入题目内容」，同时保留选项未解决错误
    await wrapper.get('#exam-question-prompt').setValue('Python 中用于定义函数的关键字是？')
    await nextTick()
    expect(wrapper.find('[data-testid="question-prompt-error"]').exists()).toBe(false)
    expect(wrapper.get('#exam-question-prompt').attributes('aria-invalid')).toBeUndefined()
    expect(wrapper.get('[data-testid="question-choice-error"]').text()).toContain('选项内容不能为空')
    expect(wrapper.get('.question-error').text()).toContain('选项内容不能为空')
    expect(wrapper.get('.question-error').text()).not.toContain('请输入题目内容')

    // 填写两个选项内容 -> 校验即时更新为「单选题必须设置一个正确答案」
    await wrapper.findAll('.choice-editor input[aria-label="选项内容"]')[0].setValue('def')
    await nextTick()
    await wrapper.findAll('.choice-editor input[aria-label="选项内容"]')[1].setValue('func')
    await nextTick()
    expect(wrapper.get('[data-testid="question-choice-error"]').text()).toContain('单选题必须设置一个正确答案')

    // 勾选正确答案 -> 所有校验错误立即清空，无需再次点击保存
    await wrapper.findAll('.choice-editor input[type="radio"]')[0].setValue(true)
    await nextTick()
    expect(wrapper.find('[data-testid="question-choice-error"]').exists()).toBe(false)
    expect(wrapper.find('.question-error').exists()).toBe(false)
    wrapper.unmount()
  })
})
