import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import DashboardAsyncState from '../DashboardAsyncState.vue'

describe('DashboardAsyncState 错误状态', () => {
  it('空错误字符串渲染内容，不被布尔属性转换成加载失败', () => {
    const wrapper = mount(DashboardAsyncState, { props: { error: '' }, slots: { default: '<p class="content">已加载</p>' } })
    expect(wrapper.find('.content').exists()).toBe(true)
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  })

  it('非空错误展示明确消息与重试按钮', async () => {
    const wrapper = mount(DashboardAsyncState, { props: { error: '成长记录加载失败' } })
    expect(wrapper.get('[role="alert"]').text()).toContain('成长记录加载失败')
    await wrapper.get('.retry-btn').trigger('click')
    expect(wrapper.emitted('retry')).toHaveLength(1)
  })
})
