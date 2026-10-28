import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import CapabilityShowcase from '../CapabilityShowcase.vue'
import { capabilities } from '../../../views/welcome/welcomeContent.js'

describe('CapabilityShowcase', () => {
  it('renders section title', () => {
    const wrapper = mount(CapabilityShowcase)
    expect(wrapper.text()).toContain('功能围绕教学任务组织')
  })

  it('renders all interface tabs', () => {
    const wrapper = mount(CapabilityShowcase)
    expect(wrapper.findAll('[role="tab"]').length).toBe(capabilities.length)
    for (const capability of capabilities) expect(wrapper.text()).toContain(capability.title)
  })

  it('updates the business visual and details when a tab is selected', async () => {
    const wrapper = mount(CapabilityShowcase)
    const notebookTab = wrapper.findAll('[role="tab"]').find(tab => tab.text().includes('Notebook实验'))
    await notebookTab.trigger('click')
    expect(notebookTab.attributes('aria-selected')).toBe('true')
    expect(wrapper.find('.cap-detail h3').text()).toBe('Notebook实验')
    expect(wrapper.find('.capability-visual').attributes('data-capability')).toBe('notebook')
    expect(wrapper.find('img').exists()).toBe(false)
  })
})
