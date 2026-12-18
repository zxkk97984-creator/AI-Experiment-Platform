import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia } from 'pinia'
import { flushPromises, mount } from '@vue/test-utils'
import StudioEditor from '../StudioEditor.vue'
import { useStudioStore } from '../../../stores/studio.js'

const api = vi.hoisted(() => ({ getTemplate: vi.fn(), saveDraft: vi.fn(), getVersions: vi.fn() }))
vi.mock('../../../api/studio.js', () => ({ studioAPI: api }))
vi.mock('../../../api/experiments.js', () => ({ experimentsAPI: {} }))
vi.mock('../../../api/environments.js', () => ({ environmentsAPI: { listAvailable: async () => ({ data: [] }) } }))
vi.mock('vue-router', () => ({
  useRouter: () => ({}),
  onBeforeRouteUpdate: vi.fn(),
  onBeforeRouteLeave: vi.fn(),
}))

describe('Studio 草稿与版本导出', () => {
  let wrapper, store, download
  const button = name => wrapper.findAll('button').find(el => el.text() === name)
  const published = { id: 20, version_number: 3, sha256: '1234567890abcdef', published_at: '2026-11-02T17:04:05' }

  beforeEach(async () => {
    vi.resetAllMocks()
    const pinia = createPinia()
    store = useStudioStore(pinia)
    download = vi.spyOn(store, 'exportDraft').mockResolvedValue()
    api.getTemplate.mockResolvedValue({ data: {
      id: 1, draft_revision: 1, name: '模板', status: 'draft', draft_cells: [],
    } })
    wrapper = mount(StudioEditor, {
      props: { templateId: 1 },
      global: { plugins: [pinia], stubs: { MarkdownCell: true, CodeCell: true } },
    })
    await flushPromises()
  })

  afterEach(() => wrapper.unmount())

  it('历史加载失败不显示旧版本或空历史，重试成功后展示新版本', async () => {
    api.getVersions.mockResolvedValueOnce({ data: [published] })
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce({ data: [{ ...published, id: 21, version_number: 4 }] })
    await button('历史版本').trigger('click')
    await flushPromises()
    expect(wrapper.get('.version-num').text()).toBe('v3')
    await wrapper.get('[aria-label="关闭版本历史"]').trigger('click')
    await button('历史版本').trigger('click')
    await flushPromises()
    expect(wrapper.find('.version-num').exists()).toBe(false)
    expect(wrapper.get('.history-modal').text()).not.toContain('暂无已发布版本')
    expect(wrapper.get('.history-modal [role=alert]').text()).toContain('加载失败')
    await button('重新加载历史').trigger('click')
    await flushPromises()
    expect(wrapper.get('.version-num').text()).toBe('v4')
  })

  it('普通导出无需写回，没有新修改也不会弹确认', async () => {
    await button('导出').trigger('click')
    expect(download).toHaveBeenCalledOnce()
    expect(api.saveDraft).not.toHaveBeenCalled()
  })

  it('未保存时取消保留本地草稿，确认后按保存→导出顺序操作', async () => {
    store.addCell('markdown')
    await button('导出').trigger('click')
    expect(download).not.toHaveBeenCalled()
    await button('取消').trigger('click')
    expect(api.saveDraft).not.toHaveBeenCalled()
    expect(store.dirty).toBe(true)
    let finish
    api.saveDraft.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    await button('导出').trigger('click')
    await button('保存并导出').trigger('click')
    expect(download).not.toHaveBeenCalled()
    finish({ data: { draft_revision: 2 } })
    await flushPromises()
    expect(store.dirty).toBe(false)
    expect(download).toHaveBeenCalledOnce()
  })

  it('保存失败不会下载上一个服务端版本', async () => {
    store.addCell('markdown')
    api.saveDraft.mockRejectedValueOnce(new Error('offline'))
    await button('导出').trigger('click')
    await button('保存并导出').trigger('click')
    await flushPromises()
    expect(store.dirty).toBe(true)
    expect(download).not.toHaveBeenCalled()
  })
})
