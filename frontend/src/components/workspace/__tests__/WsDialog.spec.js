import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import WsDialog from '../WsDialog.vue'
import WsDrawer from '../WsDrawer.vue'

const wrappers = []
function track(w) { wrappers.push(w); return w }

describe('WsDialog & WsDrawer', () => {
  beforeEach(() => {
    document.body.innerHTML = '<button id="opener">打开</button><div id="app-overlay-root" class="ws-overlay-root" data-role="admin"></div>'
    document.body.style.overflow = ''
    document.getElementById('opener').focus()
  })

  afterEach(() => {
    while (wrappers.length) wrappers.pop().unmount()
    document.body.innerHTML = ''
    document.body.style.overflow = ''
  })

  it('teleports into #app-overlay-root, traps focus with Tab, locks scroll, and restores focus on Escape', async () => {
    const opener = document.getElementById('opener')
    const wrapper = track(mount(WsDialog, {
      attachTo: document.body,
      props: { modelValue: true, title: '编辑资料', size: 'form' },
      slots: {
        default: '<input id="name-input" type="text" />',
        footer: '<button id="cancel-btn" type="button" data-cancel>取消</button><button id="save-btn" type="button">保存</button>',
      },
    }))
    await nextTick()

    const dialog = document.querySelector('#app-overlay-root .ws-dialog')
    expect(dialog).not.toBeNull()
    expect(dialog.closest('.ws-dialog-backdrop').getAttribute('data-role')).toBe('admin')
    expect(document.body.style.overflow).toBe('hidden')

    const input = document.getElementById('name-input')
    expect(document.activeElement).toBe(input)

    const saveBtn = document.getElementById('save-btn')
    const closeBtn = document.querySelector('#app-overlay-root .ws-dialog-close')
    saveBtn.focus()
    const evt = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true })
    saveBtn.dispatchEvent(evt)
    expect(document.activeElement).toBe(closeBtn)

    closeBtn.focus()
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, bubbles: true, cancelable: true }))
    expect(document.activeElement).toBe(saveBtn)

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([false])

    await wrapper.setProps({ modelValue: false })
    await nextTick()
    expect(document.body.style.overflow).toBe('')
    expect(document.activeElement).toBe(opener)
    wrapper.unmount()
  })

  it('falls back to body when #app-overlay-root is absent', async () => {
    document.body.innerHTML = ''
    const wrapper = track(mount(WsDialog, {
      attachTo: document.body,
      props: { modelValue: true, title: '无容器兜底' },
    }))
    await nextTick()
    expect(document.body.querySelector('.ws-dialog')).not.toBeNull()
    wrapper.unmount()
    expect(document.body.style.overflow).toBe('')
  })

  it('danger mode defaults focus to [data-cancel] and blocks unintended Enter submit', async () => {
    const onSubmit = vi.fn()
    const wrapper = track(mount(WsDialog, {
      attachTo: document.body,
      props: { modelValue: true, title: '禁用账号', danger: true },
      slots: {
        default: '<input id="reason" type="text" />',
        footer: '<button id="cancel" type="button" data-cancel>取消</button><button id="confirm" type="button">确认禁用</button>',
      },
    }))
    await nextTick()
    expect(document.activeElement).toBe(document.getElementById('cancel'))

    const reason = document.getElementById('reason')
    reason.focus()
    const enterOnInput = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true })
    reason.dispatchEvent(enterOnInput)
    expect(enterOnInput.defaultPrevented).toBe(true)

    const confirm = document.getElementById('confirm')
    confirm.addEventListener('keydown', e => { if (!e.defaultPrevented) onSubmit() })
    confirm.focus()
    const enterOnConfirm = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true })
    confirm.dispatchEvent(enterOnConfirm)
    expect(enterOnConfirm.defaultPrevented).toBe(true)
    expect(onSubmit).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('locks dismiss when busy and skips Escape inside nested select/date popovers', async () => {
    const wrapper = track(mount(WsDialog, {
      attachTo: document.body,
      props: { modelValue: true, title: '保存中', busy: true },
    }))
    await nextTick()

    document.querySelector('.ws-dialog-close').click()
    document.querySelector('.ws-dialog-backdrop').dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()

    await wrapper.setProps({ busy: false })
    await nextTick()

    const nested = document.createElement('div')
    nested.className = 'ws-select-menu'
    const opt = document.createElement('button')
    nested.appendChild(opt)
    document.body.appendChild(nested)
    opt.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    nested.remove()
    wrapper.unmount()
  })

  it('stacks WsDialog above WsDrawer: Escape closes top dialog only and scroll stays locked until both close', async () => {
    const drawer = track(mount(WsDrawer, {
      attachTo: document.body,
      props: { modelValue: true, title: '抽屉详情', width: 540 },
    }))
    await nextTick()
    const dialog = track(mount(WsDialog, {
      attachTo: document.body,
      props: { modelValue: true, title: '二次确认' },
    }))
    await nextTick()

    expect(document.body.style.overflow).toBe('hidden')
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    expect(dialog.emitted('update:modelValue')?.at(-1)).toEqual([false])
    expect(drawer.emitted('update:modelValue')).toBeUndefined()

    await dialog.setProps({ modelValue: false })
    await nextTick()
    expect(document.body.style.overflow).toBe('hidden')

    await drawer.setProps({ modelValue: false })
    await nextTick()
    expect(document.body.style.overflow).toBe('')
    dialog.unmount()
    drawer.unmount()
  })
})
