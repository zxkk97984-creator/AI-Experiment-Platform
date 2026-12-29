import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const chart = vi.hoisted(() => ({
  setOption: vi.fn(),
  resize: vi.fn(),
  dispose: vi.fn(),
  clear: vi.fn(),
  dispatchAction: vi.fn(),
  getDom: vi.fn(() => ({})),
}))
const useMock = vi.hoisted(() => vi.fn())
const initMock = vi.hoisted(() => vi.fn(() => chart))

vi.mock('echarts/core', () => ({ use: useMock, init: initMock }))
vi.mock('echarts/charts', () => ({ LineChart: {}, BarChart: {} }))
vi.mock('echarts/components', () => ({
  TooltipComponent: {}, GridComponent: {}, LegendComponent: {}, DataZoomComponent: {}, AriaComponent: {},
}))
vi.mock('echarts/renderers', () => ({ CanvasRenderer: {} }))

import WsEChart from '../WsEChart.vue'

const baseProps = {
  title: '请求量趋势',
  categories: ['09:00', '09:01', '09:02'],
  series: [{ name: '请求数', data: [10, 20, 30] }, { name: '错误', data: [1, 0, 2] }],
}

function mountChart(props = {}) {
  return mount(WsEChart, { props: { ...baseProps, ...props }, attachTo: document.body })
}

describe('WsEChart', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    chart.getDom.mockReturnValue(document.createElement('div'))
    globalThis.ResizeObserver = undefined
  })

  it('按需加载后初始化并渲染折线图，卸载时释放实例', async () => {
    const wrapper = mountChart()
    await flushPromises()
    expect(useMock).toHaveBeenCalled()
    expect(initMock).toHaveBeenCalledTimes(1)
    expect(chart.setOption).toHaveBeenCalled()
    const options = chart.setOption.mock.calls[0][0]
    expect(options.xAxis.data).toEqual(baseProps.categories)
    expect(options.series[0].type).toBe('line')
    expect(options.series).toHaveLength(2)
    expect(options.animation).toBe(false)
    expect(options.aria.enabled).toBe(true)
    expect(options.dataZoom).toBeUndefined() // 3 个分类不启用缩放
    wrapper.unmount()
    expect(chart.dispose).toHaveBeenCalled()
  })

  it('分类超过 12 个时为折线图启用缩放，柱状图使用 bar 类型', async () => {
    const categories = Array.from({ length: 15 }, (_, i) => `09:${String(i).padStart(2, '0')}`)
    const wrapper = mountChart({ categories, series: [{ name: '请求数', data: categories.map((_, i) => i) }], type: 'bar' })
    expect(wrapper.exists()).toBe(true)
    await flushPromises()
    const options = chart.setOption.mock.calls[0][0]
    expect(options.series[0].type).toBe('bar')
    expect(options.dataZoom).toBeTruthy()
    expect(options.dataZoom.length).toBe(2)
  })

  it('分别渲染加载、空态、错误与重试事件，过期时展示标记', async () => {
    const loading = mountChart({ loading: true })
    expect(loading.text()).toContain('正在加载图表数据')
    expect(initMock).not.toHaveBeenCalled()

    const empty = mountChart({ categories: [], series: [], emptyText: '暂无样本' })
    await flushPromises()
    expect(empty.text()).toContain('暂无样本')

    const error = mountChart({ error: '加载失败' })
    await flushPromises()
    expect(error.text()).toContain('加载失败')
    await error.findAll('button').find(b => b.text() === '重试').trigger('click')
    expect(error.emitted('retry')).toBeTruthy()

    const stale = mountChart({ stale: true, staleText: '样本已过期 5 分钟' })
    await flushPromises()
    expect(stale.text()).toContain('样本已过期 5 分钟')
  })

  it('提供可切换数据表与键盘浏览提示', async () => {
    const wrapper = mountChart()
    await flushPromises()
    const toggle = wrapper.findAll('button').find(b => b.text() === '数据表')
    await toggle.trigger('click')
    expect(wrapper.text()).toContain('收起数据表')
    expect(wrapper.text()).toContain('09:01')
    expect(wrapper.text()).toContain('20')
    const canvas = wrapper.find('.ws-chart-canvas')
    expect(canvas.attributes('tabindex')).toBe('0')
    expect(canvas.attributes('role')).toBe('img')
    await canvas.trigger('keydown', { key: 'End' })
    expect(chart.dispatchAction).toHaveBeenCalledWith({ type: 'showTip', seriesIndex: 0, dataIndex: 2 })
    await canvas.trigger('keydown', { key: 'ArrowRight' })
    expect(chart.dispatchAction).toHaveBeenLastCalledWith({ type: 'showTip', seriesIndex: 0, dataIndex: 0 })
  })
})
