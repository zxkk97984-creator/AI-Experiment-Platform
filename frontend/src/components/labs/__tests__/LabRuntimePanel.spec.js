import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import LabRuntimePanel from '../LabRuntimePanel.vue'

const runtimeMock = vi.hoisted(() => vi.fn())
vi.mock('../../../api/labs.js', () => ({ labsAPI: { runtime: runtimeMock } }))

const sample = {
  enabled: true,
  training_concurrency: 4,
  total_cpus: 8,
  total_memory_mb: 16384,
  interactive_reserved_memory_mb: 4096,
  max_kernels: 16,
  gpu_enabled: false,
  gpu_devices: [],
  queued: 2,
  running: 3,
  leases: [
    { kind: 'training', cpus: 2, memory_mb: 2048, gpu: null },
    { kind: 'interactive', cpus: 1, memory_mb: 512, gpu: null },
  ],
}

describe('LabRuntimePanel', () => {
  beforeEach(() => {
    runtimeMock.mockReset()
    runtimeMock.mockResolvedValue({ data: sample })
  })

  it('standalone 模式自动加载只读部署参数且不包含任何可编辑输入', async () => {
    const wrapper = mount(LabRuntimePanel, { props: { standalone: true } })
    await flushPromises()
    expect(runtimeMock).toHaveBeenCalledTimes(1)
    expect(wrapper.findAll('input, textarea, select').length).toBe(0)
    expect(wrapper.text()).toContain('GPU 未启用')
    expect(wrapper.text()).toContain('当前租约')
    expect(wrapper.text()).toContain('后台训练')
    expect(wrapper.text()).toContain('交互内核')
    expect(wrapper.text()).toContain('16,384 MiB')
    expect(wrapper.text()).not.toContain('GPU 设备')
  })

  it('GPU 启用时按可见性展示 GPU 设备与租约设备号', async () => {
    runtimeMock.mockResolvedValueOnce({
      data: {
        ...sample,
        gpu_enabled: true,
        gpu_devices: ['cuda:0', 'cuda:1'],
        leases: [{ kind: 'training', cpus: 2, memory_mb: 2048, gpu: 0 }],
      },
    })
    const wrapper = mount(LabRuntimePanel, { props: { standalone: true } })
    await flushPromises()
    expect(wrapper.text()).toContain('GPU 已启用')
    expect(wrapper.text()).toContain('cuda:0、cuda:1')
    expect(wrapper.text()).toContain('GPU 0')
  })

  it('刷新失败时保留上次成功读取的数据', async () => {
    const wrapper = mount(LabRuntimePanel, { props: { standalone: true } })
    await flushPromises()
    runtimeMock.mockRejectedValueOnce(new Error('offline'))
    await wrapper.vm.load()
    await flushPromises()
    expect(wrapper.text()).toContain('刷新失败')
    expect(wrapper.text()).toContain('16,384 MiB')
  })
})
