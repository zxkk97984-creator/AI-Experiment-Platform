import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import UiProgress from '../UiProgress.vue'

describe('UiProgress', () => {
  it('将低于 0 的值钳制到 0', () => {
    const wrapper = mount(UiProgress, { props: { value: -20 } })
    expect(wrapper.find('.ui-progress__bar').attributes('style')).toContain('width: 0%')
    expect(wrapper.attributes('aria-valuenow')).toBe('0')
    expect(wrapper.attributes('aria-valuemin')).toBe('0')
    expect(wrapper.attributes('aria-valuemax')).toBe('100')
  })

  it('将高于 100 的值钳制到 100', () => {
    const wrapper = mount(UiProgress, { props: { value: 145 } })
    expect(wrapper.find('.ui-progress__bar').attributes('style')).toContain('width: 100%')
    expect(wrapper.attributes('aria-valuenow')).toBe('100')
  })

  it('正常值原样暴露', () => {
    const wrapper = mount(UiProgress, { props: { value: 42 } })
    expect(wrapper.attributes('aria-valuenow')).toBe('42')
    expect(wrapper.find('.ui-progress__bar').attributes('style')).toContain('width: 42%')
  })

  it('缺失或非法值视为 0 而非报错', () => {
    const wrapper = mount(UiProgress, { props: { value: null } })
    expect(wrapper.attributes('aria-valuenow')).toBe('0')
  })
})
