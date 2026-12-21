import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import WsActionMenu from '../WsActionMenu.vue'

describe('WsActionMenu', () => {
  beforeEach(() => {
    document.body.innerHTML = '<div id="app-overlay-root" class="ws-overlay-root" data-role="admin"></div>'
  })

  afterEach(() => {
    document.body.innerHTML = ''
  })

  const items = [
    { key: 'edit', label: '编辑资料', hint: '修改基本信息' },
    { key: 'reset', label: '预览密码重置', selected: true },
    { key: 'locked', label: '无权限项', disabled: true },
    { key: 'disable', label: '禁用账号', danger: true, dividerBefore: true },
  ]

  it('stops click propagation, renders modifiers, supports keyboard nav, and restores focus on Escape', async () => {
    const rowClick = vi.fn()
    const host = mount({
      components: { WsActionMenu },
      template: '<div class="row" @click="rowClick"><WsActionMenu :items="items" @select="onSelect" /></div>',
      setup() {
        return { items, rowClick, onSelect: vi.fn() }
      },
    }, { attachTo: document.body })

    const trigger = host.get('button[aria-haspopup="menu"]')
    await trigger.trigger('click')
    await nextTick()
    expect(rowClick).not.toHaveBeenCalled()

    const menu = document.querySelector('#app-overlay-root [role="menu"]')
    expect(menu).not.toBeNull()
    expect(menu.querySelectorAll('[role="separator"]')).toHaveLength(1)
    const buttons = [...menu.querySelectorAll('[role="menuitem"]')]
    expect(buttons[3].classList.contains('is-danger')).toBe(true)
    expect(buttons[2].disabled).toBe(true)
    expect(document.activeElement).toBe(buttons[0])

    buttons[0].dispatchEvent(new KeyboardEvent('keydown', { key: 'End', bubbles: true, cancelable: true }))
    await nextTick()
    expect(document.activeElement).toBe(buttons[3])

    buttons[3].dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await nextTick()
    expect(document.querySelector('#app-overlay-root [role="menu"]')).toBeNull()
    expect(document.activeElement).toBe(trigger.element)
    host.unmount()
  })

  it('keeps only one action menu open across instances', async () => {
    const first = mount(WsActionMenu, { attachTo: document.body, props: { items } })
    const second = mount(WsActionMenu, { attachTo: document.body, props: { items } })

    await first.get('button').trigger('click')
    await nextTick()
    await second.get('button').trigger('click')
    await nextTick()

    expect(document.querySelectorAll('#app-overlay-root [role="menu"]')).toHaveLength(1)
    expect(first.get('button').attributes('aria-expanded')).toBe('false')
    expect(second.get('button').attributes('aria-expanded')).toBe('true')
    first.unmount()
    second.unmount()
  })
})
