import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { describe, expect, it, vi } from 'vitest'
import { useExperimentStore } from '../../../stores/experiment.js'
import { useProgressionStore } from '../../../stores/progression.js'
import ExperimentDetailView from '../ExperimentDetailView.vue'

const push = vi.hoisted(() => vi.fn())
vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { id: '25' }, query: { offering_id: '41' } }),
  useRouter: () => ({ push }),
}))

describe('学生实验详情侧栏', () => {
  it.each([
    ['分关实验', '学习进度', true, true],
    ['实验内容', '训练与评测', false, true],
    ['实验内容', '记录与环境', false, false],
  ])('点击「%s」原地收起和展开「%s」', async (label, section, staged, lab) => {
    push.mockClear()
    const pinia = createPinia()
    setActivePinia(pinia)
    useProgressionStore().enabled = staged
    useExperimentStore().labEnabled = lab
    const dismiss = vi.fn()
    const wrapper = mount(ExperimentDetailView, {
      attachTo: document.body,
      global: {
        plugins: [pinia],
        stubs: {
          AppLayout: {
            setup: () => ({ dismiss }),
            template: '<aside><slot name="sidebar" :dismiss="dismiss" /></aside>',
          },
          AppIcon: true,
          NotebookPlayer: true,
        },
      },
    })
    const toggle = wrapper.get('.ws-side-switcher')
    const outline = wrapper.get('#' + toggle.attributes('aria-controls'))
    expect(toggle.text()).toBe(label)
    expect(outline.text()).toContain(section)
    expect(outline.isVisible()).toBe(true)

    await toggle.trigger('click')
    expect(toggle.attributes('aria-expanded')).toBe('false')
    expect(outline.isVisible()).toBe(false)
    await toggle.trigger('click')
    expect(toggle.attributes('aria-expanded')).toBe('true')
    expect(outline.isVisible()).toBe(true)
    expect(push).not.toHaveBeenCalled()
    expect(dismiss).not.toHaveBeenCalled()
    wrapper.unmount()
  })
})
