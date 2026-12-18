import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import OfferingDetailView from '../OfferingDetailView.vue'
import { toDateTimeLocal } from '../../../utils/format.js'

const { api, grades } = vi.hoisted(() => ({
  api: { get: vi.fn(), options: vi.fn(), students: vi.fn(), templates: vi.fn(), experiments: vi.fn(), release: vi.fn() },
  grades: { bindingOptions: vi.fn(), changeBinding: vi.fn() },
}))
vi.mock('../../../api/offerings.js', () => ({ offeringsAPI: api }))
vi.mock('../../../api/gradebook.js', () => ({ gradebookAPI: grades }))
// GradebookBindingField 新增服务端预检（fe-gradebook 专题12）；本文件验证发布/回读规则，
// 以旧后端 404 的降级语义（返回 null）保留「保存计分归属期间锁定发布」的原行为覆盖。
vi.mock('../../../components/teacher/gradebook/preflight.js', async original => ({
  ...(await original()),
  requestGradebookPreflight: vi.fn().mockResolvedValue(null),
}))
vi.mock('../../../stores/auth.js', () => ({ useAuthStore: () => ({ role: 'teacher', isTeacher: true }) }))
vi.mock('vue-router', async (original) => ({
  ...(await original()), useRouter: () => ({}), useRoute: () => ({ params: { id: '10' } }),
}))

const current = {
  id: 77, entry_kind: 'lesson', entry_id: 42, status: 'published', assessment_id: 19,
  opens_at: '2031-03-04T05:06:07', deadline: '2031-03-05T06:07:08Z',
}
const categories = [{ key: 'labs', title: '实验' }, { key: 'projects', title: '项目' }]
const binding = { kind: 'experiment', entry: 'lesson:42', id: 77, enabled: true, category_key: 'projects' }
let wrapper
const publish = () => wrapper.get('.task-submit button')
const template = () => wrapper.get('.task-template select')
const assessment = () => wrapper.findAll('.task-form-grid select')[1]
const dates = () => wrapper.findAll('.task-form-grid input[type="datetime-local"]')
const category = () => wrapper.get('.task-binding select')

async function pick(key) {
  await template().setValue(key)
  await flushPromises()
}

beforeEach(async () => {
  vi.resetAllMocks()
  api.get.mockResolvedValue({ data: { id: 10, course_id: 1, status: 'active' } })
  api.options.mockResolvedValue({ data: { items: [] } })
  api.students.mockResolvedValue({ data: { items: [] } })
  api.templates.mockResolvedValue({ data: { tasks: [], experiments: [
    { kind: 'lesson', id: 42, title: '实验 A', assessments: [{ id: 19, version: 3 }] },
    { kind: 'module', id: 42, title: '实验 B', assessments: [] },
  ] } })
  api.experiments.mockResolvedValue({ data: { items: [current] } })
  api.release.mockResolvedValue({ data: { id: 77, status: 'published' } })
  grades.bindingOptions.mockResolvedValue({ data: { categories, bindings: [binding] } })
  wrapper = mount(OfferingDetailView, {
    global: { stubs: { AppLayout: { template: '<main><slot /></main>' }, LabAssessmentPanel: true, StageClassProgressPanel: true, RouterLink: true } },
  })
  await flushPromises()
})
afterEach(() => wrapper.unmount())

describe('教学班实验发布', () => {
  it('重发保留本班评测、开放时间、截止时间及分类，未编辑时不截掉秒', async () => {
    await pick('lesson:42')
    expect(assessment().element.value).toBe('19')
    expect(dates().map(field => field.element.value)).toEqual([toDateTimeLocal(current.opens_at), toDateTimeLocal(current.deadline)])
    expect(category().element.value).toBe('projects')
    await publish().trigger('click')
    expect(api.release).toHaveBeenCalledWith(10, expect.objectContaining({
      entry_kind: 'lesson', entry_id: 42, assessment_id: 19,
      opens_at: '2031-03-04T05:06:07.000Z', deadline: '2031-03-05T06:07:08.000Z',
      gradebook_binding: { enabled: true, category_key: 'projects' },
    }))
  })

  it('切换到同编号的独立模块时，不能把前一课时的期限和成绩分类带过去', async () => {
    await pick('lesson:42')
    await dates()[0].setValue('2031-04-01T10:30')
    await dates()[1].setValue('2031-04-02T12:45')
    await pick('module:42')
    expect(dates().map(field => field.element.value)).toEqual(['', ''])
    await publish().trigger('click')
    expect(api.release).toHaveBeenCalledWith(10, expect.objectContaining({
      entry_kind: 'module', entry_id: 42, assessment_id: null, opens_at: null, deadline: null,
      gradebook_binding: { enabled: true, category_key: 'labs' },
    }))
  })

  it('未完成回读前禁止发布；切换模板后慢响应不能覆盖新表单', async () => {
    let finish
    api.experiments.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    await pick('lesson:42')
    expect(publish().element.disabled).toBe(true)
    await pick('module:42')
    expect(publish().element.disabled).toBe(false)
    await dates()[1].setValue('2031-04-08T13:30')
    finish({ data: { items: [current] } })
    await flushPromises()
    expect(dates()[1].element.value).toBe('2031-04-08T13:30')
    expect(category().element.value).toBe('labs')
  })

  it.each(['delivery', 'binding'])('读取失败（%s）时可重试，不用默认值重发', async source => {
    const method = source === 'delivery' ? api.experiments : grades.bindingOptions
    method.mockRejectedValueOnce(new Error('offline'))
    await pick('lesson:42')
    expect(publish().element.disabled).toBe(true)
    await wrapper.get('.task-form-grid [role="alert"] button').trigger('click')
    await flushPromises()
    expect(assessment().element.value).toBe('19')
    expect(publish().element.disabled).toBe(false)
    expect(api.release).not.toHaveBeenCalled()
  })

  it('已发布但不计入课程总评的实验不会在重发时被自动勾选', async () => {
    grades.bindingOptions.mockResolvedValue({ data: { categories, bindings: [] } })
    await pick('lesson:42')
    expect(wrapper.get('.task-binding input[type="checkbox"]').element.checked).toBe(false)
    await publish().trigger('click')
    expect(api.release.mock.calls[0][1].gradebook_binding.enabled).toBe(false)
  })

  it('自定义分类无 labs 时必须明确选择，不能显示项目却提交 labs', async () => {
    grades.bindingOptions.mockResolvedValue({ data: { categories: [categories[1]], bindings: [] } })
    await pick('module:42')
    expect(publish().element.disabled).toBe(true)
    await category().setValue('projects')
    expect(publish().element.disabled).toBe(false)
    await publish().trigger('click')
    expect(api.release.mock.calls[0][1].gradebook_binding.category_key).toBe('projects')
  })

  it('计分归属没有返回完整名单时阻止发布，不把空响应当作未计分', async () => {
    grades.bindingOptions.mockResolvedValueOnce({ data: { categories } })
    await pick('lesson:42')
    expect(publish().element.disabled).toBe(true)
    expect(wrapper.get('.task-form-grid [role="alert"]').text()).toContain('读取本班实验设置失败')
  })

  it('单独保存总评归属时锁定发布和模板选择，不允许两条写请求竞速', async () => {
    await pick('lesson:42')
    // GradebookBindingField 新契约：归属未变化时不发保存请求；改为另一分类以进入保存竞态。
    await category().setValue('labs')
    let finish
    grades.changeBinding.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    await wrapper.get('.task-binding button.btn-secondary').trigger('click')
    expect(publish().element.disabled).toBe(true)
    expect(template().element.disabled).toBe(true)
    finish({ data: { ok: true } })
    await flushPromises()
    expect(publish().element.disabled).toBe(false)
    expect(api.release).not.toHaveBeenCalled()
  })

  it('发布请求未完成时锁定选择，避免把结果挂到另一实验', async () => {
    let finish
    api.release.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    await pick('module:42')
    await publish().trigger('click')
    expect(template().element.disabled).toBe(true)
    expect(dates()[0].element.disabled).toBe(true)
    finish({ data: { id: 81, status: 'published' } })
    await flushPromises()
    expect(template().element.disabled).toBe(false)
  })
})
