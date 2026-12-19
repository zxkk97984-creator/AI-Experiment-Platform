import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import WsSearchSelect from '../WsSearchSelect.vue'

describe('WsSearchSelect', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    document.body.innerHTML = '<div id="app-overlay-root" class="ws-overlay-root" data-role="admin"></div>'
  })

  afterEach(() => {
    vi.useRealTimers()
    document.body.innerHTML = ''
  })

  it('waits for IME compositionend, debounces 250ms, and aborts/ignores stale responses', async () => {
    let resolveFirst
    let firstSignal
    const fetcher = vi.fn()
      .mockImplementationOnce((q, { signal }) => {
        firstSignal = signal
        return new Promise(resolve => { resolveFirst = resolve })
      })
      .mockResolvedValueOnce([{ value: 2, label: '陈思远', code: 'teacher_chen', meta: '计算机学院' }])

    const wrapper = mount(WsSearchSelect, {
      attachTo: document.body,
      props: { fetcher, loadOnOpen: false, placeholder: '选择教师' },
    })

    await wrapper.get('button.ws-select-trigger').trigger('click')
    await nextTick()
    const input = document.querySelector('#app-overlay-root .ws-select-menu input')

    input.dispatchEvent(new Event('compositionstart', { bubbles: true }))
    input.value = '张'
    input.dispatchEvent(new Event('input', { bubbles: true }))
    await vi.advanceTimersByTimeAsync(400)
    expect(fetcher).not.toHaveBeenCalled()

    input.dispatchEvent(new Event('compositionend', { bubbles: true }))
    await vi.advanceTimersByTimeAsync(249)
    expect(fetcher).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1)
    expect(fetcher).toHaveBeenCalledTimes(1)
    expect(firstSignal.aborted).toBe(false)

    // New query aborts stale request
    input.value = '陈'
    input.dispatchEvent(new Event('input', { bubbles: true }))
    expect(firstSignal.aborted).toBe(true)
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()

    // Resolve stale first request after second already succeeded
    resolveFirst([{ value: 1, label: '张明远', code: 'teacher_zhang' }])
    await flushPromises()

    const opts = [...document.querySelectorAll('#app-overlay-root [role="option"]')]
    expect(opts).toHaveLength(1)
    expect(opts[0].textContent).toContain('陈思远')
    wrapper.unmount()
  })

  it('preserves selected option labels across pages and handles forbidden/error states', async () => {
    const fetcher = vi.fn().mockRejectedValueOnce({ response: { status: 403 } })
    const wrapper = mount(WsSearchSelect, {
      attachTo: document.body,
      props: {
        modelValue: 10,
        selectedOptions: [{ value: 10, label: '张明远', code: 'teacher_zhang' }],
        fetcher,
      },
    })
    expect(wrapper.text()).toContain('张明远')
    expect(wrapper.text()).toContain('teacher_zhang')

    await wrapper.get('button.ws-select-trigger').trigger('click')
    await flushPromises()
    expect(document.querySelector('#app-overlay-root .ws-select-menu').textContent).toContain('无权限')
    wrapper.unmount()
  })
})
