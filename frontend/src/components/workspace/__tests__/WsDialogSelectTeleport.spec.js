import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, nextTick, ref } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import WsDialog from '../WsDialog.vue'
import WsSelect from '../WsSelect.vue'
import WsGlobalSearch from '../WsGlobalSearch.vue'
import { searchAPI } from '../../../api/search.js'
import { useAuthStore } from '../../../stores/auth.js'

vi.mock('../../../api/search.js', () => ({ searchAPI: { global: vi.fn() } }))

const options = [
  { value: 'student', label: '学生' },
  { value: 'teacher', label: '教师' },
]

async function openDialog() {
  document.querySelector('#open-dialog').click()
  await nextTick()
  await nextTick()
}

async function chooseOption(label) {
  document.querySelector('#host-role').click()
  await nextTick()
  const option = [...document.querySelectorAll('#app-overlay-root [role="option"]')]
    .find(node => node.textContent.includes(label))
  expect(option).toBeTruthy()
  option.click()
  await nextTick()
}

describe('WsDialog / WsSelect overlay Teleport stability', () => {
  let errorSpy
  let warnSpy

  beforeEach(() => {
    document.body.innerHTML = '<div id="app-overlay-root" class="ws-overlay-root" data-role="admin"></div>'
    errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
    warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
  })

  afterEach(() => {
    expect(errorSpy).not.toHaveBeenCalled()
    expect(warnSpy).not.toHaveBeenCalled()
    errorSpy.mockRestore()
    warnSpy.mockRestore()
    document.body.innerHTML = ''
    document.body.style.overflow = ''
  })

  it('reopens a WsDialog after selecting a nested WsSelect option without Vue runtime errors', async () => {
    const Host = defineComponent({
      components: { WsDialog, WsSelect },
      setup() {
        return { dialogOpen: ref(false), role: ref('student'), options }
      },
      template: `
        <div class="host-page">
          <button id="open-dialog" type="button" @click="dialogOpen = true">打开弹窗</button>
          <WsDialog v-model="dialogOpen" title="编辑用户">
            <WsSelect id="host-role" v-model="role" :options="options" aria-label="用户角色" />
          </WsDialog>
        </div>
      `,
    })
    const wrapper = mount(Host, { attachTo: document.body })
    await nextTick()

    await openDialog()
    expect(document.querySelector('#app-overlay-root .ws-dialog')).not.toBeNull()

    await chooseOption('教师')
    expect(wrapper.findComponent(WsSelect).props('modelValue')).toBe('teacher')

    // Close the dialog through its own close button, then reopen it.
    document.querySelector('#app-overlay-root .ws-dialog-close').click()
    await nextTick()
    await nextTick()
    expect(document.querySelector('#app-overlay-root .ws-dialog')).toBeNull()

    await openDialog()
    expect(document.querySelector('#app-overlay-root .ws-dialog')).not.toBeNull()
    expect(document.querySelector('#host-role').textContent).toContain('教师')

    wrapper.unmount()
    await nextTick()
  })

  it('navigates to another RouterView route in the same tick as closing a dialog with nested WsSelect', async () => {
    const NextPage = defineComponent({ template: '<div class="next-page">下一页</div>' })
    let router
    const Page = defineComponent({
      components: { WsDialog, WsSelect },
      setup() {
        const dialogOpen = ref(false)
        const role = ref('student')
        function closeAndLeave() {
          // Same synchronous tick: flip dialog modelValue and push a new route so
          // the current RouterView component unmounts while the dialog closes.
          dialogOpen.value = false
          router.push('/next')
        }
        return { dialogOpen, role, options, closeAndLeave }
      },
      template: `
        <div class="current-page">
          <button id="open-dialog" type="button" @click="dialogOpen = true">打开弹窗</button>
          <WsDialog v-model="dialogOpen" title="编辑用户">
            <WsSelect id="host-role" v-model="role" :options="options" aria-label="用户角色" />
            <button id="close-and-leave" type="button" @click="closeAndLeave">关闭并离开</button>
          </WsDialog>
        </div>
      `,
    })

    router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/current', component: Page },
        { path: '/next', component: NextPage },
      ],
    })
    await router.push('/current')
    await router.isReady()

    const wrapper = mount(defineComponent({ template: '<RouterView />' }), {
      attachTo: document.body,
      global: { plugins: [router] },
    })
    await flushPromises()

    await openDialog()
    expect(document.querySelector('#app-overlay-root .ws-dialog')).not.toBeNull()

    await chooseOption('教师')
    document.querySelector('#close-and-leave').click()
    await flushPromises()
    await nextTick()

    expect(router.currentRoute.value.path).toBe('/next')
    expect(document.querySelector('.next-page')).not.toBeNull()
    expect(document.querySelector('#app-overlay-root .ws-dialog')).toBeNull()

    wrapper.unmount()
  })

  it('WsGlobalSearch clears query, results, and error state when closed and reopened', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.setUser({ id: 1, role: 'admin', username: 'admin' })
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/admin', component: { template: '<div />' } }],
    })
    await router.push('/admin')
    await router.isReady()

    searchAPI.global.mockResolvedValueOnce({
      data: { courses: [{ id: 1, title: '课程 A', route: '/admin/courses' }] },
    })
    const wrapper = mount(WsGlobalSearch, {
      attachTo: document.body,
      props: { modelValue: true, allowedPrefixes: ['/admin'], debounceMs: 0 },
      global: { plugins: [pinia, router] },
    })
    await nextTick()
    const input = document.querySelector('#app-overlay-root input[role="combobox"]')
    input.value = '课程'
    input.dispatchEvent(new Event('input', { bubbles: true }))
    await new Promise(resolve => setTimeout(resolve, 10))
    await flushPromises()
    expect(document.querySelector('#app-overlay-root [role="option"]')).not.toBeNull()

    // Close and reopen: query and cached results must be cleared.
    await wrapper.setProps({ modelValue: false })
    await nextTick()
    await wrapper.setProps({ modelValue: true })
    await nextTick()
    const reopened = document.querySelector('#app-overlay-root input[role="combobox"]')
    expect(reopened.value).toBe('')
    expect(document.querySelector('#app-overlay-root [role="option"]')).toBeNull()

    // Error state is also cleared on close.
    searchAPI.global.mockRejectedValueOnce(new Error('search down'))
    reopened.value = '失败'
    reopened.dispatchEvent(new Event('input', { bubbles: true }))
    await new Promise(resolve => setTimeout(resolve, 10))
    await flushPromises()
    expect(document.querySelector('#app-overlay-root').textContent).toContain('搜索暂时失败')

    await wrapper.setProps({ modelValue: false })
    await nextTick()
    await wrapper.setProps({ modelValue: true })
    await nextTick()
    const reopenedAgain = document.querySelector('#app-overlay-root input[role="combobox"]')
    expect(reopenedAgain.value).toBe('')
    expect(document.querySelector('#app-overlay-root').textContent).not.toContain('搜索暂时失败')

    wrapper.unmount()
  })
})
