// 我的练习：统计卡、提交历史、空态与排队中的提交
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createRouter, createWebHistory } from 'vue-router'
import { createPinia } from 'pinia'

const api = vi.hoisted(() => ({ getMine: vi.fn() }))
vi.mock('../../../api/practice.js', () => ({ practiceAPI: api, adminPracticeAPI: {} }))

import PracticeMineView from '../PracticeMineView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', component: { template: '<div />' } },
    { path: '/student/practice/mine', component: PracticeMineView },
    { path: '/student/practice', component: { template: '<div class="center" />' } },
    { path: '/student/practice/submissions/:id', component: { template: '<div class="submission" />' } },
  ],
})

const historyRow = {
  id: 21,
  problem_id: 3,
  problem_title: '统计列表中所有正数的和',
  difficulty: 'easy',
  score: 100,
  max_score: 100,
  grading_status: 'completed',
  grading_mode: 'deterministic',
  created_at: '2026-10-13T02:00:00Z',
}

async function mountView() {
  router.push('/student/practice/mine')
  await router.isReady()
  return mount(PracticeMineView, {
    global: {
      plugins: [router, createPinia()],
      stubs: { AppLayout: { template: '<div class="layout"><slot /></div>' } },
    },
  })
}

describe('PracticeMineView', () => {
  beforeEach(() => vi.resetAllMocks())

  it('渲染统计与提交历史', async () => {
    api.getMine.mockResolvedValue({
      data: {
        summary: { solved_count: 3, total_score: 270, avg_score: 67.5, accuracy: 0.75, submission_count: 5, daily_submission_cap: 20, daily_submissions_used: 4 },
        items: [historyRow],
        total: 1,
      },
    })
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('已通过题目')
    expect(wrapper.findAll('.m-value').map(node => node.text())).toEqual(['3道', '270', '67.5', '75%'])
    expect(wrapper.text()).toContain('统计列表中所有正数的和')
    expect(wrapper.text()).toContain('100 / 100')
    expect(wrapper.text()).toContain('今日已提交 4 / 20 次')
    expect(wrapper.text()).not.toContain('成长记录')
    expect(Object.keys(api)).toEqual(['getMine'])
  })

  it.each([
    [0, '0%'],
    [0.5, '50%'],
    [0.3333, '33.33%'],
    [0.07, '7%'],
    [1, '100%'],
    [null, '—'],
  ])('按接口返回的比例展示正确率：%s → %s', async (accuracy, expected) => {
    api.getMine.mockResolvedValue({
      data: { summary: { accuracy, avg_score: accuracy === null ? null : 0 }, items: [], total: 0 },
    })
    const wrapper = await mountView()
    await flushPromises()
    const metric = label => wrapper.findAll('.metric')
      .find(item => item.get('.m-label').text() === label).get('.m-value').text()
    expect(metric('正确率')).toBe(expected)
    expect(metric('平均分')).toBe(accuracy === null ? '—' : '0')
  })

  it('没有记录时展示空态引导', async () => {
    api.getMine.mockResolvedValue({ data: { summary: {}, items: [], total: 0 } })
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('还没有练习记录')
  })

  it('排队中的提交展示名次并可跳转反馈页', async () => {
    api.getMine.mockResolvedValue({
      data: {
        summary: { solved_count: 0 },
        items: [{ ...historyRow, id: 22, grading_status: 'queued', queue_position: 3, score: null }],
        total: 1,
      },
    })
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('排队中（第 3 位）')
    expect(wrapper.find('a[href="/student/practice/submissions/22"]').exists()).toBe(true)
  })

  it('额度耗尽时提示今日额度已用完且不伪造重置时间，显式返回时才展示', async () => {
    api.getMine.mockResolvedValueOnce({ data: { summary: { submission_count: 5 }, items: [historyRow], total: 1, meta: { quota_exhausted: true } } })
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('今日额度已用完')
    expect(wrapper.text()).toContain('共 5 次提交')
    expect(wrapper.text()).not.toContain('下次重置时间')
    wrapper.unmount()

    api.getMine.mockResolvedValueOnce({
      data: { summary: {}, items: [historyRow], total: 1, meta: { quota_exhausted: true, next_reset_at: '2026-10-14T00:00:00Z' } },
    })
    const wrapper2 = await mountView()
    await flushPromises()
    expect(wrapper2.text()).toContain('下次重置时间')
    wrapper2.unmount()
  })

  it('展示提交版本与判题方式，卸载后停止轮询', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    try {
      api.getMine.mockResolvedValue({
        data: {
          summary: {},
          items: [{ ...historyRow, id: 25, grading_mode: 'ai', grading_version: 3, grading_version_stale: true, grading_status: 'queued', queue_position: 1 }],
          total: 1,
        },
      })
      const wrapper = await mountView()
      await flushPromises()
      expect(wrapper.text()).toContain('AI 综合')
      expect(wrapper.text()).toContain('v3')
      expect(wrapper.text()).toContain('旧版本')
      wrapper.unmount()
      await vi.advanceTimersByTimeAsync(9000)
      expect(api.getMine).toHaveBeenCalledTimes(1)
    } finally {
      vi.useRealTimers()
    }
  })

  it('S04: 在途排队项展示已等待时长，且在 Worker 离线时标明服务暂未响应', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'Date'] })
    try {
      vi.setSystemTime(new Date('2026-12-23T16:31:00Z'))
      api.getMine.mockResolvedValue({
        data: {
          summary: { solved_count: 0, submission_count: 1 },
          items: [{
            ...historyRow,
            id: 62128,
            grading_status: 'queued',
            queue_position: 1,
            score: null,
            created_at: '2026-12-23T16:30:07Z',
          }],
          total: 1,
          meta: {
            server_time: '2026-12-23T16:31:00Z',
            queue: { queued: 1, running: 0, max_concurrent: 2, worker_online: false, active_workers: 0 },
          },
        },
      })
      const wrapper = await mountView()
      await flushPromises()
      expect(wrapper.text()).toContain('已等待 53 秒')
      expect(wrapper.text()).toContain('判题服务暂未响应')
      wrapper.unmount()
    } finally {
      vi.useRealTimers()
    }
  })
})
