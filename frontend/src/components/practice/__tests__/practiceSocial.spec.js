// 批次 6：徽章墙 / 打卡日历 / 成长曲线（窄屏降级）/ 榜单组件的 opt-in 与只读行为
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'

const social = vi.hoisted(() => ({
  leaderboard: vi.fn(),
  setOptIn: vi.fn(),
  getOverview: vi.fn(),
  getOptIn: vi.fn(),
  recalculate: vi.fn(),
  scopes: vi.fn(),
}))
vi.mock('../../../api/practice.js', () => ({ practiceAPI: {}, practiceSocialAPI: social }))

import PracticeBadgeWall from '../PracticeBadgeWall.vue'
import PracticeCheckinCalendar from '../PracticeCheckinCalendar.vue'
import PracticeGrowthChart from '../PracticeGrowthChart.vue'
import PracticeScopeBoard from '../PracticeScopeBoard.vue'

const BADGES = [
  { key: 'first_solved', label: '首题通关', description: '通过第一道练习题', threshold: 1, progress: 1, earned: true, awarded_at: '2026-10-13T02:00:00Z' },
  { key: 'solved_10', label: '十题达成', description: '累计通过 10 道练习题', threshold: 10, progress: 3, earned: false, awarded_at: null },
]

function boardPayload(overrides = {}) {
  return {
    board: 'deterministic',
    scope: 'platform',
    scope_id: 0,
    total: 2,
    truncated: false,
    anonymized: true,
    opt_in: false,
    items: [
      { rank: 1, display_name: '同学 AAAA11', solved_count: 3, total_score: 250, avg_score: 83.33, achieved_at: '2026-10-13T02:00:00Z', is_me: false },
      { rank: 1, display_name: '同学 BBBB22', solved_count: 3, total_score: 250, avg_score: 83.33, achieved_at: '2026-10-13T02:00:00Z', is_me: true },
    ],
    podium: [],
    me: null,
    window: null,
    generated_at: '2026-10-13T03:00:00Z',
    recalculated_at: '2026-10-13T03:00:00Z',
    ...overrides,
  }
}

function withPodium(payload) {
  return { ...payload, podium: payload.items.slice(0, 3) }
}

describe('PracticeBadgeWall', () => {
  it('已获得显示获得时间，未获得显示条件与进度', () => {
    const wrapper = mount(PracticeBadgeWall, { props: { badges: BADGES } })
    const items = wrapper.findAll('.practice-achievement')
    expect(items).toHaveLength(2)
    expect(items[0].classes()).toContain('earned')
    expect(items[0].text()).toContain('已获得')
    expect(items[1].classes()).not.toContain('earned')
    expect(items[1].text()).toContain('累计通过 10 道练习题')
    expect(items[1].text()).toContain('3/10')
  })

  it('没有徽章数据时给出空态而不是报错', () => {
    const wrapper = mount(PracticeBadgeWall, { props: { badges: [] } })
    expect(wrapper.text()).toContain('还没有徽章数据')
  })
})

describe('PracticeCheckinCalendar', () => {
  it('固定展示当月全部日期，只高亮当月有新增通关的日期', () => {
    const wrapper = mount(PracticeCheckinCalendar, {
      props: {
        activeDates: ['2026-09-30', '2026-10-12', '2026-10-13', '2026-11-01'],
        streakDays: 2,
        today: '2026-10-13',
      },
    })
    const cells = wrapper.findAll('.day:not(.blank)')
    expect(cells).toHaveLength(31)
    expect(wrapper.findAll('.day.active')).toHaveLength(2)
    expect(cells[0].attributes('aria-label')).toBe('2026-10-01 未打卡')
    expect(cells[30].attributes('aria-label')).toBe('2026-10-31 未打卡')
    expect(wrapper.find('.day.today').attributes('aria-label')).toBe('2026-10-13 已打卡')
    expect(wrapper.text()).toContain('2026 年 10 月')
    expect(wrapper.text()).toContain('本月打卡 2 天')
    expect(wrapper.text()).toContain('连续 2 天')
  })

  it('跨月后自动切换为下个月的月历', () => {
    const wrapper = mount(PracticeCheckinCalendar, {
      props: {
        activeDates: ['2026-11-03'],
        streakDays: 1,
        today: '2026-11-20',
      },
    })
    const cells = wrapper.findAll('.day:not(.blank)')
    expect(cells).toHaveLength(30)
    expect(cells[0].attributes('aria-label')).toBe('2026-11-01 未打卡')
    expect(wrapper.find('.day.active').attributes('aria-label')).toBe('2026-11-03 已打卡')
    expect(wrapper.text()).toContain('2026 年 11 月')
    expect(wrapper.text()).toContain('本月打卡 1 天')
  })

  it('月历首格按周一开头对齐', () => {
    const wrapper = mount(PracticeCheckinCalendar, {
      props: { today: '2026-10-01' },
    })
    // 2026-10-01 是周四，前面应有 3 个空位
    const all = wrapper.findAll('.day')
    expect(all).toHaveLength(34)
    expect(all.slice(0, 3).every((cell) => cell.classes().includes('blank'))).toBe(true)
    expect(all[3].text()).toBe('1')
  })
})

describe('PracticeGrowthChart', () => {
  const points = [
    { date: '2026-10-12', passed_count: 1, submissions: 2, avg_score: 80 },
    { date: '2026-10-13', passed_count: 2, submissions: 3, avg_score: 90 },
  ]

  it('宽屏渲染折线图（含两条序列）', () => {
    const wrapper = mount(PracticeGrowthChart, { props: { points, narrow: false } })
    expect(wrapper.findAll('polyline')).toHaveLength(2)
    expect(wrapper.find('.growth-list').exists()).toBe(false)
  })

  it('窄屏降级为逐日列表，不渲染 svg', () => {
    const wrapper = mount(PracticeGrowthChart, { props: { points, narrow: true } })
    expect(wrapper.find('svg').exists()).toBe(false)
    const rows = wrapper.findAll('.growth-row')
    expect(rows).toHaveLength(2)
    expect(rows[1].text()).toContain('通过 2 题')
    expect(rows[1].text()).toContain('平均分 90')
  })

  it('没有数据时给出空态', () => {
    const wrapper = mount(PracticeGrowthChart, { props: { points: [] } })
    expect(wrapper.text()).toContain('近 30 天还没有练习记录')
  })
})

describe('PracticeScopeBoard', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    social.scopes.mockResolvedValue({ data: { items: [{ id: 7, code: 'BD24-2', name: '大数据二班', entry_year: 2024, major: { name: '大数据专业' } }], current_class_id: 7 } })
    social.leaderboard.mockImplementation(async ({ scope }) => ({ data: withPodium(boardPayload({ scope, scope_id: scope === 'administrative_class' ? 7 : 0 })) }))
  })

  async function mountBoard(props = {}, initial = '/student/practice/leaderboard') {
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/student/practice/leaderboard', component: PracticeScopeBoard }, { path: '/teacher/practice/leaderboard', component: PracticeScopeBoard }] })
    await router.push(initial); await router.isReady()
    const wrapper = mount(PracticeScopeBoard, { props, global: { plugins: [createPinia(), router] } })
    await flushPromises()
    return { wrapper, router }
  }

  it('默认全平台榜展示前三名、本人摘要和并列名次，未加入时保留开关', async () => {
    const { wrapper } = await mountBoard({ showOptIn: true })
    const rows = wrapper.findAll('tbody tr')
    expect(rows).toHaveLength(2)
    const podium = wrapper.findAll('.podium article')
    expect(podium).toHaveLength(3)
    expect(podium[0].text()).toContain('#1')
    // 两人并列第一时，空缺名次从 #2 起补齐
    expect(podium[2].classes()).toContain('vacant')
    expect(podium[2].text()).toContain('#2')
    expect(podium[2].text()).toContain('虚位以待')
    expect(wrapper.text()).toContain('我的名次')
    expect(wrapper.text()).toContain('你尚未加入全平台榜')
    expect(wrapper.get('input[type="checkbox"]').element.checked).toBe(false)
  })

  it('只有一人上榜时补足 #2、#3 两张占位卡', async () => {
    social.leaderboard.mockResolvedValue({ data: withPodium(boardPayload({ total: 1, items: [boardPayload().items[0]] })) })
    const { wrapper } = await mountBoard({ showOptIn: true })
    const podium = wrapper.findAll('.podium article')
    expect(podium).toHaveLength(3)
    expect(podium[0].text()).toContain('同学 AAAA11')
    expect(podium[1].text()).toContain('#2')
    expect(podium[1].classes()).toContain('vacant')
    expect(podium[2].text()).toContain('#3')
    expect(podium[2].classes()).toContain('vacant')
  })

  it('学生切换到我的班级时使用行政班ID而非课程教学班', async () => {
    const { wrapper, router } = await mountBoard({ showOptIn: true })
    await wrapper.findAll('button').find(button => button.text() === '我的班级').trigger('click')
    await flushPromises()
    expect(social.leaderboard).toHaveBeenLastCalledWith({ scope: 'administrative_class', scope_id: 7, board: 'deterministic', view: 'top' })
    expect(router.currentRoute.value.query).toMatchObject({ scope: 'class', class_id: '7' })
  })

  it('查看本人名次写入URL并恢复，前三名仍来自完整榜单', async () => {
    social.leaderboard.mockResolvedValueOnce({ data: withPodium(boardPayload()) }).mockResolvedValueOnce({
      data: withPodium(boardPayload({ view: 'me', window: [boardPayload().items[1]], me: { ...boardPayload().items[1], is_me: true } })),
    })
    const { wrapper, router } = await mountBoard({ showOptIn: true })
    await wrapper.findAll('button').find(button => button.text() === '查看我的名次').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.view).toBe('me')
    expect(social.leaderboard).toHaveBeenLastCalledWith(expect.objectContaining({ view: 'me', scope: 'platform' }))
    expect(wrapper.findAll('.podium article')).toHaveLength(3)
    expect(wrapper.findAll('tbody tr')).toHaveLength(1)
    expect(wrapper.findAll('button').some(button => button.text() === '返回榜单')).toBe(true)
  })

  it('刷新和前进后退从URL恢复范围，旧范围迟到响应不覆盖当前榜单', async () => {
    let resolveOld
    social.leaderboard.mockImplementationOnce(() => new Promise(resolve => { resolveOld = resolve }))
    const { wrapper, router } = await mountBoard({ showOptIn: true })
    await router.push('/student/practice/leaderboard?scope=class&class_id=7&board=ai&view=me')
    await flushPromises()
    expect(wrapper.text()).toContain('AI 综合')
    resolveOld({ data: boardPayload({ items: [], total: 0 }) }); await flushPromises()
    expect(social.leaderboard).toHaveBeenLastCalledWith({ scope: 'administrative_class', scope_id: 7, board: 'ai', view: 'me' })
  })

  it('教师有多个授权行政班时明确选择，写入班级ID后再请求', async () => {
    social.scopes.mockResolvedValue({ data: { items: [
      { id: 7, code: 'D-01', name: '大数据1班', entry_year: 2024, major: { name: '大数据专业' } },
      { id: 8, code: 'D-02', name: '大数据2班', entry_year: 2024, major: { name: '大数据专业' } },
    ] } })
    const { wrapper, router } = await mountBoard({ readonly: true }, '/teacher/practice/leaderboard')
    await wrapper.findAll('button').find(button => button.text() === '行政班').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('请选择行政班')
    expect(social.leaderboard).toHaveBeenCalledTimes(1)
    const select = wrapper.find('select[aria-label="选择行政班"]')
    await select.setValue('8')
    await flushPromises()
    expect(router.currentRoute.value.query).toMatchObject({ scope: 'class', class_id: '8' })
    expect(social.leaderboard).toHaveBeenLastCalledWith({ scope: 'administrative_class', scope_id: 8, board: 'deterministic', view: 'top' })
  })

  it('学生未分行政班时明确提示，仍可查看全平台', async () => {
    social.scopes.mockResolvedValue({ data: { items: [], current_class_id: null } })
    const { wrapper } = await mountBoard({ showOptIn: true }, '/student/practice/leaderboard?scope=class')
    expect(wrapper.text()).toContain('尚未分配行政班')
    expect(social.leaderboard).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('全平台')
  })

  it('教师只读视角不渲染 opt-in、本人摘要或个人入口', async () => {
    social.leaderboard.mockResolvedValue({ data: withPodium(boardPayload({ opt_in: null })) })
    const { wrapper } = await mountBoard({ readonly: true }, '/teacher/practice/leaderboard')
    expect(wrapper.find('input[type="checkbox"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('我的名次')
    expect(wrapper.text()).not.toContain('查看我的名次')
    expect(wrapper.findAll('tbody tr')).toHaveLength(2)
  })

  it('空榜给出空态而不是伪造前三名', async () => {
    social.leaderboard.mockResolvedValue({ data: boardPayload({ items: [], total: 0, me: null, podium: [] }) })
    const { wrapper } = await mountBoard({ showOptIn: true })
    expect(wrapper.text()).toContain('还没有人完成练习')
    expect(wrapper.find('.podium').exists()).toBe(false)
  })
})
