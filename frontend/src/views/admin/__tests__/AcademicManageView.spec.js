import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'

vi.mock('../../../api/academics.js', () => ({ academicsAPI: {} }))
vi.mock('../../../api/administrative.js', () => ({ administrativeAPI: {} }))
vi.mock('../../../stores/app.js', () => ({ useAppStore: () => ({ showToast: vi.fn() }) }))

import AcademicManageView from '../AcademicManageView.vue'

async function mountPage(path = '/admin/academics') {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/admin/academics', component: AcademicManageView }],
  })
  await router.push(path); await router.isReady()
  const wrapper = mount(AcademicManageView, {
    global: {
      plugins: [router],
      stubs: {
        AppLayout: { template: '<div><slot /></div>' },
        AdministrativeClassesPanel: { template: '<div class="classes-panel">专业与行政班内容</div>' },
        AcademicTermsPanel: { template: '<div class="terms-panel">学期内容</div>' },
        AdministrativeMigrationPanel: { template: '<div class="migration-panel">旧数据核对内容</div>' },
      },
    },
  })
  await flushPromises()
  return { wrapper, router }
}

describe('管理员教务管理页', () => {
  beforeEach(() => vi.clearAllMocks())

  it('默认展示专业与行政班，不混用课程教学班入口', async () => {
    const { wrapper } = await mountPage()
    const tabs = wrapper.findAll('nav button')
    expect(tabs.map(tab => tab.text())).toEqual(['专业与行政班', '学期', '旧数据归属核对'])
    expect(tabs[0].attributes('aria-current')).toBe('page')
    expect(wrapper.find('.classes-panel').exists()).toBe(true)
    expect(wrapper.text()).toContain('课程教学名单请前往授课安排')
  })

  it('栏目写入URL并支持刷新和前进后退', async () => {
    const { wrapper, router } = await mountPage()
    await wrapper.findAll('nav button')[1].trigger('click'); await flushPromises()
    expect(router.currentRoute.value.query.tab).toBe('terms')
    expect(wrapper.find('.terms-panel').exists()).toBe(true)
    await router.push('/admin/academics?tab=migration'); await flushPromises()
    expect(wrapper.find('.migration-panel').exists()).toBe(true)
    await router.back(); await flushPromises()
    expect(wrapper.find('.terms-panel').exists()).toBe(true)
  })

  it('无参数和非法栏目均回到专业与行政班', async () => {
    const invalid = await mountPage('/admin/academics?tab=unknown')
    expect(invalid.wrapper.find('.classes-panel').exists()).toBe(true)
    expect(invalid.wrapper.findAll('nav button')[0].attributes('aria-current')).toBe('page')
    invalid.wrapper.unmount()
    const clean = await mountPage('/admin/academics')
    expect(clean.wrapper.find('.classes-panel').exists()).toBe(true)
  })
})
