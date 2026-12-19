import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import WsSelect from '../WsSelect.vue'

describe('WsSelect', () => {
  beforeEach(() => {
    document.body.innerHTML = '<div id="app-overlay-root" class="ws-overlay-root" data-role="student"></div>'
  })

  afterEach(() => {
    document.body.innerHTML = ''
  })

  const options = [
    { value: 'all', label: '全部级别' },
    { value: 'error', label: 'ERROR 及以上', disabled: true },
    { value: 'warn', label: 'WARNING 及以上' },
    { value: 'info', label: 'INFO' },
  ]

  it('supports keyboard navigation skipping disabled options and Escape cancels without mutating', async () => {
    const wrapper = mount(WsSelect, {
      attachTo: document.body,
      props: { modelValue: 'all', options, ariaLabel: '日志级别' },
    })
    const trigger = wrapper.get('button.ws-select-trigger')
    await trigger.trigger('keydown', { key: 'ArrowDown' })
    await nextTick()

    const listbox = document.querySelector('#app-overlay-root [role="listbox"]')
    expect(listbox).not.toBeNull()
    const items = [...listbox.querySelectorAll('[role="option"]')]
    expect(items[0].getAttribute('aria-selected')).toBe('true')
    expect(document.activeElement).toBe(items[0])

    // ArrowDown skips disabled index 1 -> index 2
    items[0].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true, cancelable: true }))
    await nextTick()
    expect(document.activeElement).toBe(items[2])

    // Escape closes without emitting update:modelValue and restores focus
    items[2].dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await nextTick()
    expect(document.querySelector('#app-overlay-root [role="listbox"]')).toBeNull()
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    expect(document.activeElement).toBe(trigger.element)

    // Reopen, jump End, press Enter to select 'info'
    await trigger.trigger('keydown', { key: 'ArrowDown' })
    await nextTick()
    const reopened = document.querySelector('#app-overlay-root [role="listbox"]')
    reopened.dispatchEvent(new KeyboardEvent('keydown', { key: 'End', bubbles: true, cancelable: true }))
    await nextTick()
    reopened.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }))
    await nextTick()
    expect(wrapper.emitted('update:modelValue')).toEqual([['info']])
    wrapper.unmount()
  })

  it('keeps only one select menu open at a time', async () => {
    const first = mount(WsSelect, { attachTo: document.body, props: { options, ariaLabel: '第一个' } })
    const second = mount(WsSelect, { attachTo: document.body, props: { options, ariaLabel: '第二个' } })

    await first.get('button.ws-select-trigger').trigger('click')
    await nextTick()
    expect(document.querySelectorAll('#app-overlay-root [role="listbox"]')).toHaveLength(1)

    await second.get('button.ws-select-trigger').trigger('click')
    await nextTick()
    expect(document.querySelectorAll('#app-overlay-root [role="listbox"]')).toHaveLength(1)
    expect(first.get('button.ws-select-trigger').attributes('aria-expanded')).toBe('false')
    expect(second.get('button.ws-select-trigger').attributes('aria-expanded')).toBe('true')

    first.unmount()
    second.unmount()
  })

  it('waits for compositionend before filtering options when filterable', async () => {
    const wrapper = mount(WsSelect, {
      attachTo: document.body,
      props: {
        filterable: true,
        options: [
          { value: 1, label: '机器学习' },
          { value: 2, label: '程序设计' },
        ],
      },
    })
    await wrapper.get('button.ws-select-trigger').trigger('click')
    await nextTick()
    const input = document.querySelector('#app-overlay-root input[type="search"]')
    input.dispatchEvent(new Event('compositionstart', { bubbles: true }))
    input.value = '机器'
    input.dispatchEvent(new Event('input', { bubbles: true }))
    await nextTick()
    expect(document.querySelectorAll('#app-overlay-root [role="option"]')).toHaveLength(2)

    input.dispatchEvent(new Event('compositionend', { bubbles: true }))
    await nextTick()
    expect(document.querySelectorAll('#app-overlay-root [role="option"]')).toHaveLength(1)
    wrapper.unmount()
  })
})
