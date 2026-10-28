import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import WelcomeHero from '../WelcomeHero.vue'
import { heroContent, heroFeatures } from '../../../views/welcome/welcomeContent.js'

describe('WelcomeHero', () => {
  it('renders hero copy and feature summary', () => {
    const wrapper = mount(WelcomeHero)
    expect(wrapper.text()).toContain(heroContent.title)
    expect(wrapper.text()).toContain(heroContent.description)
    for (const feature of heroFeatures) expect(wrapper.text()).toContain(feature.title)
  })

  it('renders both action buttons', () => {
    const wrapper = mount(WelcomeHero)
    const buttons = wrapper.findAll('button')
    expect(buttons.some(button => button.text().includes(heroContent.primaryAction))).toBe(true)
    expect(buttons.some(button => button.text().includes(heroContent.secondaryAction))).toBe(true)
  })

  it('emits login from the primary action', async () => {
    const wrapper = mount(WelcomeHero)
    const button = wrapper.findAll('button').find(item => item.text().includes(heroContent.primaryAction))
    await button.trigger('click')
    expect(wrapper.emitted('login')).toBeTruthy()
  })

  it('emits explore from the secondary action', async () => {
    const wrapper = mount(WelcomeHero)
    const button = wrapper.findAll('button').find(item => item.text().includes(heroContent.secondaryAction))
    await button.trigger('click')
    expect(wrapper.emitted('explore')).toBeTruthy()
  })

  it('renders an interactive learning workflow instead of a screenshot', async () => {
    const wrapper = mount(WelcomeHero)
    expect(wrapper.find('.workflow-canvas').exists()).toBe(true)
    expect(wrapper.find('img').exists()).toBe(false)
    const feedbackButton = wrapper.findAll('.stage-nav button').find(button => button.text().includes('反馈'))
    await feedbackButton.trigger('click')
    expect(wrapper.find('.stage-heading h2').text()).toBe('不只一个分数')
  })
})
