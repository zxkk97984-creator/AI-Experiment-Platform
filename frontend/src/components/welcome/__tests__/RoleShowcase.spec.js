import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import RoleShowcase from '../RoleShowcase.vue'
import { roles } from '../../../views/welcome/welcomeContent.js'

describe('RoleShowcase', () => {
  it('renders section title', () => {
    const wrapper = mount(RoleShowcase)
    expect(wrapper.text()).toContain('同一平台，各自专注')
  })

  it('renders all supported role tabs', () => {
    const wrapper = mount(RoleShowcase)
    expect(wrapper.findAll('.role-tabs [role="tab"]').length).toBe(roles.length)
    for (const role of roles) expect(wrapper.text()).toContain(role.title)
  })

  it('changes workspace content when a role is selected', async () => {
    const wrapper = mount(RoleShowcase)
    const teacherTab = wrapper.findAll('.role-tabs [role="tab"]').find(tab => tab.text().includes('教师'))
    await teacherTab.trigger('click')
    expect(teacherTab.attributes('aria-selected')).toBe('true')
    expect(wrapper.find('.role-intro h3').text()).toBe('教师工作空间')
    expect(wrapper.find('.role-desc').text()).toBe(roles[1].desc)
    for (const task of roles[1].tasks) expect(wrapper.text()).toContain(task)
  })

  it('emits login from the final action', async () => {
    const wrapper = mount(RoleShowcase)
    await wrapper.find('.cta-btn').trigger('click')
    expect(wrapper.emitted('login')).toBeTruthy()
  })
})
