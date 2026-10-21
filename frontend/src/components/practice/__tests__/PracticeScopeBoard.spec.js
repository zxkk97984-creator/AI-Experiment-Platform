import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { ref } from 'vue'
import { createPinia } from 'pinia'

const api = vi.hoisted(() => ({ scopes: vi.fn(), leaderboard: vi.fn(), setOptIn: vi.fn() }))
const routing = vi.hoisted(() => ({ route: null, push: vi.fn() }))
vi.mock('../../../api/practice.js', () => ({ practiceSocialAPI: api }))
vi.mock('vue-router', () => ({ useRoute: () => routing.route, useRouter: () => ({ push: routing.push }) }))

import PracticeScopeBoard from '../PracticeScopeBoard.vue'

enableAutoUnmount(afterEach)

const scopes = { data: { items: [{ id: 7, name: '二班', entry_year: 2024, major: { name: '大数据' } }], current_class_id: 7 } }

function deferred() {
  let resolve, reject
  const promise = new Promise((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}

function mountBoard(props, initialQuery = {}) {
  const query = ref(initialQuery)
  const queryReads = vi.fn()
  routing.route = { path: '/practice/leaderboard', get query() { queryReads(); return query.value } }
  const wrapper = mount(PracticeScopeBoard, { props, global: { plugins: [createPinia()] } })
  return { wrapper, query, queryReads }
}

beforeEach(() => {
  vi.resetAllMocks()
  api.scopes.mockResolvedValue(scopes)
  api.leaderboard.mockResolvedValue({ data: { items: [], total: 0 } })
})

describe('行政班范围加载重试', () => {
  it.each([
    ['学生恢复本人班级和名次窗口', { showOptIn: true },
      { scope: 'class', class_id: '7', board: 'ai', view: 'me' }, scopes, 7, 'me'],
    ['教师自动选中唯一班级', { readonly: true },
      { scope: 'class', board: 'ai' }, { data: { ...scopes.data, current_class_id: null } }, 7, 'top'],
    ['教师恢复多个班级中的指定班级', { readonly: true },
      { scope: 'class', class_id: '8', board: 'ai' }, { data: { current_class_id: null, items: [
        ...scopes.data.items, { id: 8, name: '三班', entry_year: 2024, major: { name: '大数据' } },
      ] } }, 8, 'top'],
  ])('%s，重试成功后立即展示榜单', async (_, props, query, scopeResponse, classId, view) => {
    api.scopes.mockRejectedValueOnce(new Error('范围服务暂时不可用')).mockResolvedValue(scopeResponse)
    const row = { rank: 1, display_name: '重试后的同学', total_score: 80, solved_count: 1 }
    api.leaderboard.mockResolvedValue({ data: { items: [row], window: [row], total: 1 } })
    const { wrapper } = mountBoard(props, query)
    await flushPromises()
    expect(api.leaderboard).not.toHaveBeenCalled()
    const retry = wrapper.find('.scope-error button')
    expect(retry.text()).toBe('重试')

    await retry.trigger('click')
    await flushPromises()

    expect(api.scopes).toHaveBeenCalledTimes(2)
    expect(api.leaderboard).toHaveBeenCalledExactlyOnceWith({
      scope: 'administrative_class', scope_id: classId, board: 'ai', view,
    })
    expect(wrapper.find('.scope-error').exists()).toBe(false)
    expect(wrapper.text()).toContain('重试后的同学')
  })

  it('重试期间离开页面，迟到响应不再恢复加载', async () => {
    const pending = deferred()
    api.scopes.mockRejectedValueOnce(new Error('暂时不可用')).mockReturnValueOnce(pending.promise)
    const { wrapper, queryReads } = mountBoard({ readonly: true }, { scope: 'class' })
    await flushPromises()
    await wrapper.find('.scope-error button').trigger('click')
    wrapper.unmount()
    queryReads.mockClear()
    pending.resolve(scopes)
    await flushPromises()
    expect(queryReads).not.toHaveBeenCalled()
    expect(api.leaderboard).not.toHaveBeenCalled()
  })

  it('重试再次失败时保留重试入口，不请求不确定的班级榜', async () => {
    api.scopes.mockRejectedValue(new Error('暂时不可用'))
    const { wrapper } = mountBoard({ readonly: true }, { scope: 'class' })
    await flushPromises()
    await wrapper.find('.scope-error button').trigger('click')
    await flushPromises()
    expect(api.scopes).toHaveBeenCalledTimes(2)
    expect(wrapper.find('.scope-error button').text()).toBe('重试')
    expect(api.leaderboard).not.toHaveBeenCalled()
  })

  it('重试过程中路由变化，成功后使用最新的评分类型', async () => {
    const pending = deferred()
    api.scopes.mockRejectedValueOnce(new Error('暂时不可用')).mockReturnValueOnce(pending.promise)
    const { wrapper, query } = mountBoard({ readonly: true }, { scope: 'class', board: 'ai' })
    await flushPromises()
    await wrapper.find('.scope-error button').trigger('click')
    query.value = { scope: 'class', class_id: '7' }
    await flushPromises()
    pending.resolve({ data: { ...scopes.data, current_class_id: null } })
    await flushPromises()
    expect(api.leaderboard).toHaveBeenCalledExactlyOnceWith({
      scope: 'administrative_class', scope_id: 7, board: 'deterministic', view: 'top',
    })
  })
})

describe.each([
  ['教师', { readonly: true }],
  ['学生', { showOptIn: true }],
])('%s排行榜异步清理', (_, props) => {
  it.each(['成功', '失败'])('范围请求迟到%s时，不恢复已卸载页面的路由监听和榜单加载', async outcome => {
    const pending = deferred()
    api.scopes.mockReturnValueOnce(pending.promise)
    const { wrapper, query, queryReads } = mountBoard(props)
    await flushPromises()
    expect(api.scopes).toHaveBeenCalledTimes(1)

    wrapper.unmount()
    queryReads.mockClear()
    if (outcome === '成功') pending.resolve(scopes)
    else pending.reject(new Error('范围加载失败'))
    await flushPromises()

    // Reading this reactive source after disposal would reveal a resumed initializer
    // or an orphaned watcher, even though usePracticeLoad fences the HTTP request.
    expect(queryReads).not.toHaveBeenCalled()
    query.value = { scope: 'class', class_id: '7', board: 'ai' }
    await flushPromises()
    expect(queryReads).not.toHaveBeenCalled()
    expect(api.leaderboard).not.toHaveBeenCalled()
    expect(routing.push).not.toHaveBeenCalled()
  })

  it('正常加载后按路由切榜，卸载后停止监听', async () => {
    const { wrapper, query, queryReads } = mountBoard(props)
    await flushPromises()
    expect(api.leaderboard).toHaveBeenCalledTimes(1)
    query.value = { scope: 'class', class_id: '7', board: 'ai' }
    await flushPromises()
    expect(api.leaderboard).toHaveBeenLastCalledWith({ scope: 'administrative_class', scope_id: 7, board: 'ai', view: 'top' })

    wrapper.unmount()
    queryReads.mockClear()
    api.leaderboard.mockClear()
    query.value = { board: 'deterministic' }
    await flushPromises()
    expect(queryReads).not.toHaveBeenCalled()
    expect(api.leaderboard).not.toHaveBeenCalled()
  })
})
