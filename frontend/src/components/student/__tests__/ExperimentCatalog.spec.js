/** ExperimentCatalog 实验目录展示组件契约测试：props 渲染与事件上抛 */
import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import ExperimentCatalog from '../ExperimentCatalog.vue'

function makeProps(overrides = {}) {
  return {
    items: [
      { id: 1, name: 'Python 数据分析实验', learning_status: 'not_started', last_learning_at: null },
      { id: 2, name: '机器学习入门', learning_status: 'graded', last_learning_at: '2026-08-01T08:00:00Z' },
    ],
    loading: false,
    failed: false,
    total: 2,
    page: 1,
    pageCount: 1,
    activeStatus: '',
    query: '',
    sortBy: 'default',
    summary: { total: 2, not_started: 1, started: 0, submitted: 0, graded: 1 },
    ...overrides,
  }
}

function mountCatalog(props = makeProps()) {
  return mount(ExperimentCatalog, {
    props,
  })
}

describe('ExperimentCatalog', () => {
  it('加载中渲染骨架屏', () => {
    const wrapper = mountCatalog(makeProps({ loading: true }))
    expect(wrapper.find('[aria-label="正在加载实验模块"]').exists()).toBe(true)
  })

  it('加载失败渲染重试并上抛 retry 事件', async () => {
    const wrapper = mountCatalog(makeProps({ failed: true }))
    expect(wrapper.text()).toContain('实验模块加载失败')
    await wrapper.get('.retry-button').trigger('click')
    expect(wrapper.emitted('retry')).toHaveLength(1)
  })

  it('空数据时区分筛选态与无数据态文案', () => {
    const empty = mountCatalog(makeProps({ items: [], total: 0, query: '不存在' }))
    expect(empty.text()).toContain('没有找到匹配的实验模块')
    const plain = mountCatalog(makeProps({ items: [], total: 0 }))
    expect(plain.text()).toContain('暂无可学习的实验模块')
  })

  it('渲染行数与操作按钮，点击上抛 open 事件携带模块', async () => {
    const wrapper = mountCatalog()
    expect(wrapper.findAll('tbody tr')).toHaveLength(2)
    await wrapper.findAll('.enter-button')[0].trigger('click')
    expect(wrapper.emitted('open')[0][0]).toEqual({ id: 1, name: 'Python 数据分析实验', learning_status: 'not_started', last_learning_at: null })
  })

  it('状态 tab 跟随 activeStatus prop 并上抛 select-status', async () => {
    const wrapper = mountCatalog(makeProps({ activeStatus: 'graded' }))
    const gradedTab = wrapper.findAll('[role="tab"]').find((tab) => tab.text().includes('已评分'))
    expect(gradedTab.attributes('aria-selected')).toBe('true')
    await gradedTab.trigger('click')
    expect(wrapper.emitted('select-status')[0][0]).toBe('graded')
  })

  it('搜索输入与排序选择上抛更新事件', async () => {
    const wrapper = mountCatalog()
    await wrapper.find('input[type="search"]').setValue('Python')
    expect(wrapper.emitted('update:query')[0][0]).toBe('Python')
    await wrapper.find('select').setValue('name_asc')
    expect(wrapper.emitted('update:sort-by')[0][0]).toBe('name_asc')
  })

  it('分页按钮上抛 page 事件', async () => {
    const wrapper = mountCatalog(makeProps({ total: 12, page: 1, pageCount: 2 }))
    await wrapper.get('[aria-label="第 2 页"]').trigger('click')
    expect(wrapper.emitted('page')[0][0]).toBe(2)
  })

  it('S05：展示开放起止时间，并在未开放/已截止时禁用入口与说明原因；已评分过期仍可只读查看', async () => {
    const wrapper = mountCatalog(makeProps({
      items: [
        {
          id: 103,
          name: '列表数据统计·基础实验',
          learning_status: 'started',
          window_status: 'ended',
          access_status: 'ended',
          can_enter: false,
          unavailable_reason: '已过开放截止时间',
          opens_at: '2026-11-11T05:15:38Z',
          deadline: '2026-12-21T04:15:38Z',
        },
        {
          id: 104,
          name: '未开始开放窗口实验',
          learning_status: 'not_started',
          window_status: 'not_open',
          access_status: 'not_open',
          can_enter: false,
          unavailable_reason: '尚未到达开放时间',
          opens_at: '2027-01-01T00:00:00Z',
          deadline: '2027-02-01T00:00:00Z',
        },
        {
          id: 141,
          name: '已评分历史实验',
          learning_status: 'graded',
          window_status: 'ended',
          access_status: 'read_only',
          can_enter: true,
          opens_at: '2026-10-01T00:00:00Z',
          deadline: '2026-11-01T00:00:00Z',
        },
      ],
      total: 3,
    }))

    const rows = wrapper.findAll('tbody tr')
    expect(rows).toHaveLength(3)

    // 已截止进行中实验：显示开放时间与已截止状态，禁用按钮
    expect(rows[0].text()).toContain('开放时间：')
    expect(rows[0].text()).toContain('已截止')
    expect(rows[0].text()).toContain('进行中')
    expect(rows[0].text()).toContain('已过开放截止时间')
    const endedBtn = rows[0].get('.enter-button')
    expect(endedBtn.attributes('disabled')).toBeDefined()
    await endedBtn.trigger('click')
    expect(wrapper.emitted('open')).toBeUndefined()

    // 未开放实验：禁用按钮
    expect(rows[1].text()).toContain('未开放')
    expect(rows[1].text()).toContain('尚未到达开放时间')
    expect(rows[1].get('.enter-button').attributes('disabled')).toBeDefined()

    // 已评分历史实验：保留可进入查看
    const gradedBtn = rows[2].get('.enter-button')
    expect(gradedBtn.attributes('disabled')).toBeUndefined()
    expect(gradedBtn.text()).toBe('查看实验')
    await gradedBtn.trigger('click')
    expect(wrapper.emitted('open')[0][0].id).toBe(141)
  })
})
