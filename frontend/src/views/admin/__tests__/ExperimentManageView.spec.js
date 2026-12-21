import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ExperimentManageView from '../ExperimentManageView.vue'

const api = vi.hoisted(() => ({
  listModules: vi.fn(),
  publishModule: vi.fn(),
  unpublishModule: vi.fn(),
}))
const showToast = vi.hoisted(() => vi.fn())

vi.mock('../../../api/experiments.js', () => ({ experimentsAPI: api }))
vi.mock('../../../stores/app.js', () => ({ useAppStore: () => ({ showToast }) }))

const rows = [
  { id: 1, name: '循环实验 · 累加器', description: '观察循环中的累加结果。', status: 'draft', updated_at: '2026-12-17T08:00:00Z' },
  { id: 2, name: '列表与字典', description: '按学生姓名检索成绩。', status: 'published', updated_at: '2026-12-17T09:00:00Z' },
]

async function mountView() {
  const wrapper = mount(ExperimentManageView, {
    global: {
      stubs: {
        teleport: true,
        RouterLink: { props: ['to'], template: '<a :href="to"><slot /></a>' },
        AppLayout: { template: '<main><slot /></main>' },
      },
    },
  })
  await flushPromises()
  return wrapper
}

describe('ExperimentManageView', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    api.listModules.mockResolvedValue({ data: { items: rows } })
    api.publishModule.mockResolvedValue({ data: { ...rows[0], status: 'published' } })
    api.unpublishModule.mockResolvedValue({ data: { ...rows[1], status: 'draft' } })
  })

  it('渲染实验模块并提供环境档位入口（无独立 Studio 伪造路由）', async () => {
    const wrapper = await mountView()
    expect(wrapper.text()).toContain('实验模块')
    expect(wrapper.text()).toContain('列表与字典')
    expect(wrapper.find('a[href="/admin/environments"]').exists()).toBe(true)
    expect(wrapper.html()).not.toContain('/admin/studio')
  })

  it('发布草稿直接调用 publishModule，下架需在危险确认弹窗中确认', async () => {
    const wrapper = await mountView()
    const pubBtn = wrapper.findAll('tbody button').find((b) => b.text().trim() === '发布')
    await pubBtn.trigger('click')
    await flushPromises()
    expect(api.publishModule).toHaveBeenCalledWith(1)

    const unpubBtn = wrapper.findAll('tbody button').find((b) => b.text().trim() === '下架')
    await unpubBtn.trigger('click')
    expect(api.unpublishModule).not.toHaveBeenCalled()
    const dialog = wrapper.get('[role="dialog"]')
    expect(dialog.text()).toContain('列表与字典')
    expect(dialog.text()).toContain('不会被删除')
    await dialog.findAll('button').find((b) => b.text().trim() === '确认下架').trigger('click')
    await flushPromises()
    expect(api.unpublishModule).toHaveBeenCalledWith(2)
  })

  it('下架被阻止时保留弹窗并展示关联对象与可达路径', async () => {
    api.unpublishModule.mockRejectedValueOnce({
      response: {
        status: 409,
        data: {
          detail: {
            message: '存在关联教学班',
            fields: { offerings: [{ id: 15, name: '2024 级大数据合班' }] },
          },
        },
      },
    })
    const wrapper = await mountView()
    await wrapper.findAll('tbody button').find((b) => b.text().trim() === '下架').trigger('click')
    await wrapper.findAll('[role="dialog"] button').find((b) => b.text().trim() === '确认下架').trigger('click')
    await flushPromises()
    const dialog = wrapper.get('[role="dialog"]')
    expect(dialog.text()).toContain('存在关联教学班')
    expect(dialog.text()).toContain('2024 级大数据合班')
    expect(dialog.find('a[href="/admin/offerings/15"]').exists()).toBe(true)
  })
})
