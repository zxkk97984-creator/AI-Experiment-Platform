import { expect, it, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import ExamQuestionEditView from '../ExamQuestionEditView.vue'
import { examsAPI } from '../../../api/exams.js'

vi.mock('vue-router', async importOriginal => ({
  ...await importOriginal(),
  useRoute: () => ({ params: { id: '8' }, query: {}, meta: { role: 'teacher' } }),
  useRouter: () => ({ push: vi.fn() }),
}))
vi.mock('../../../api/gradebook.js', () => ({
  gradebookAPI: { bindingOptions: async () => ({ data: { exams: [{ id: 7, title: '正考' }] } }) },
}))
vi.mock('../../../api/exams.js', () => ({
  examsAPI: {
    get: async () => ({ data: { id: 8, status: 'draft', title: '补考', course_id: 1, offering_id: 3 } }),
    getQuestions: async () => ({ data: { items: [] } }),
    makeupCandidates: vi.fn(),
    update: vi.fn(),
  },
}))

it('补考预选与保存互斥，不能抢先写入暂时清空的名单', async () => {
  setActivePinia(createPinia())
  let releaseCandidates, releaseSave
  examsAPI.makeupCandidates.mockReturnValue(new Promise(resolve => { releaseCandidates = resolve }))
  examsAPI.update.mockReturnValue(new Promise(resolve => { releaseSave = resolve }))
  const wrapper = mount(ExamQuestionEditView, {
    global: { stubs: { AppLayout: { template: '<main><slot /></main>' }, TaskAudiencePicker: true, GradebookBindingField: true, Teleport: true } },
  })
  await flushPromises()
  const original = wrapper.get('.publish-panel select')
  const save = wrapper.get('.save-settings')
  await original.setValue('7')
  expect(examsAPI.makeupCandidates).toHaveBeenCalledWith(7)
  expect(save.element.disabled).toBe(true)
  await save.trigger('click')
  expect(examsAPI.update).not.toHaveBeenCalled()

  releaseCandidates({ data: { student_ids: [2, 5] } })
  await flushPromises()
  expect(save.element.disabled).toBe(false)
  await save.trigger('click')
  expect(examsAPI.update.mock.calls[0][1]).toMatchObject({
    makeup_for_id: 7, makeup_rule: 'highest', audience_mode: 'whitelist_only', whitelist_student_ids: [2, 5],
  })
  expect(wrapper.findAll('.publish-panel select').every(field => field.element.disabled)).toBe(true)
  releaseSave(await examsAPI.get())
  await flushPromises()
  expect(wrapper.get('.publish-panel select').element.disabled).toBe(false)
  wrapper.unmount()
})
