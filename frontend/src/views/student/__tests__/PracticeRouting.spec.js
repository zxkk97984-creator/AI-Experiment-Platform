import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { createPinia } from 'pinia'
import PracticeProblemView from '../PracticeProblemView.vue'
const api = vi.hoisted(() => ({ getProblem: vi.fn(), getSubmission: vi.fn(), submit: vi.fn() }))
vi.mock('../../../api/practice.js', () => ({ practiceAPI: api }))
enableAutoUnmount(afterEach)
const detail = id => ({ id, title: `题目 ${id}`, status: 'published', starter_code: 'pass', grading_mode: 'deterministic' })
async function setup() {
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/student/practice/problems/:id', component: PracticeProblemView },
    { path: '/student/practice/mine', component: { template: '<p>我的记录</p>' } },
    { path: '/student/practice/submissions/:id', component: { template: '<p>提交详情</p>' } },
    { path: '/student/practice', component: { template: '<p>题库列表</p>' } },
  ] })
  await router.push('/student/practice/problems/1?search=sum&page=2')
  const wrapper = mount({ template: '<router-view />' }, { global: { plugins: [router, createPinia()], stubs: {
    AppLayout: { template: '<div><slot /></div>' }, Teleport: true,
    PracticeCodeEditor: {
      props: ['modelValue'],
      emits: ['update:modelValue'],
      setup() {
        return {
          captureSelection: () => ({ anchor: 4, head: 4 }),
          restoreFocus: sel => { window.__lastRestoredSelection = sel },
        }
      },
      template: `<textarea :value="modelValue" @input="$emit('update:modelValue', $event.target.value)" />`,
    },
  } } })
  await flushPromises()
  return { wrapper, router }
}
describe('练习作答生命周期', () => {
  beforeEach(() => { vi.resetAllMocks(); api.getProblem.mockImplementation(id => Promise.resolve({ data: detail(id) })) })
  it('离开确认取消保留代码，确认后恢复原题库筛选', async () => {
    const { wrapper, router } = await setup()
    await wrapper.find('textarea').setValue('print(42)')
    await wrapper.find('nav button').trigger('click'); await flushPromises()
    expect(wrapper.find('[role="dialog"]').text()).toContain('尚未提交')
    window.__lastRestoredSelection = null
    await wrapper.findAll('button').find(button => button.text() === '继续编辑').trigger('click'); await flushPromises()
    expect(router.currentRoute.value.params.id).toBe('1')
    expect(wrapper.find('textarea').element.value).toBe('print(42)')
    expect(window.__lastRestoredSelection).toEqual({ anchor: 4, head: 4 })
    await wrapper.find('nav button').trigger('click'); await flushPromises()
    await wrapper.findAll('button').find(button => button.text() === '放弃并离开').trigger('click'); await flushPromises()
    expect(router.currentRoute.value.path).toBe('/student/practice')
    expect(router.currentRoute.value.query).toEqual({ search: 'sum', page: '2' })
  })
  it('切题时迟到的旧题反馈不会覆盖新题，离开后不再轮询', async () => {
    let finishOld
    api.getProblem.mockImplementation(id => Promise.resolve({ data: { ...detail(id), latest_submission_id: id === '1' ? 11 : null } }))
    api.getSubmission.mockImplementation(() => new Promise(resolve => { finishOld = resolve }))
    const { wrapper, router } = await setup()
    await router.push('/student/practice/problems/2'); await flushPromises()
    finishOld({ data: { id: 11, problem: { title: '旧反馈' }, grading_status: 'queued' } }); await flushPromises()
    expect(wrapper.text()).toContain('题目 2')
    expect(wrapper.text()).not.toContain('旧反馈')
    await router.push('/student/practice'); await flushPromises()
    expect(api.getSubmission).toHaveBeenCalledTimes(1)
  })
  it('重复提交只发一次，反馈失败不误报提交失败', async () => {
    let finishSubmit
    api.submit.mockImplementation(() => new Promise(resolve => { finishSubmit = resolve }))
    api.getSubmission.mockRejectedValue({ response: { status: 503 } })
    const { wrapper } = await setup()
    await wrapper.find('form').trigger('submit'); await wrapper.find('form').trigger('submit')
    expect(api.submit).toHaveBeenCalledTimes(1)
    finishSubmit({ data: { id: 12 } }); await flushPromises()
    expect(wrapper.text()).toContain('反馈加载失败')
    expect(wrapper.find('.submit-error').exists()).toBe(false)
  })
})
