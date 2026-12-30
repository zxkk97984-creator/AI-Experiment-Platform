import { beforeEach, describe, expect, it, vi } from 'vitest'
import { computed, reactive } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'

const pushMock = vi.hoisted(() => vi.fn())
const contextLoadMock = vi.hoisted(() => vi.fn(() => Promise.resolve([])))
const setPendingCountsMock = vi.hoisted(() => vi.fn())
const contextState = vi.hoisted(() => ({ termName: '2026 年秋季学期' }))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: pushMock }),
}))

vi.mock('../../../stores/auth.js', () => ({
  useAuthStore: () => reactive({ role: 'admin', user: { id: 907, real_name: '系统管理员' } }),
}))

vi.mock('../../../stores/adminContext.js', () => ({
  useAdminContext: () => ({
    currentTermName: computed(() => contextState.termName),
    load: contextLoadMock,
    setPendingCounts: setPendingCountsMock,
  }),
}))

vi.mock('../../../api/users.js', () => ({
  usersAPI: { list: vi.fn() },
}))
vi.mock('../../../api/courses.js', () => ({
  coursesAPI: { list: vi.fn() },
}))
vi.mock('../../../api/experiments.js', () => ({
  experimentsAPI: { listModules: vi.fn() },
}))
vi.mock('../../../api/practice.js', () => ({
  adminPracticeAPI: {
    listProblems: vi.fn(),
    listAppeals: vi.fn(),
    getUsage: vi.fn(),
  },
}))
vi.mock('../../../api/aiGrading.js', () => ({
  aiGradingAPI: {
    listGrades: vi.fn(),
    getStatus: vi.fn(),
  },
}))
vi.mock('../../../api/accountManagement.js', () => ({
  accountAPI: { audit: vi.fn() },
}))
vi.mock('../../../api/client.js', () => ({
  default: { get: vi.fn() },
}))

import { usersAPI } from '../../../api/users.js'
import { coursesAPI } from '../../../api/courses.js'
import { experimentsAPI } from '../../../api/experiments.js'
import { adminPracticeAPI } from '../../../api/practice.js'
import { aiGradingAPI } from '../../../api/aiGrading.js'
import { accountAPI } from '../../../api/accountManagement.js'
import client from '../../../api/client.js'
import DashboardView from '../DashboardView.vue'

async function mountPage() {
  const wrapper = mount(DashboardView, {
    global: {
      stubs: {
        AppLayout: { template: '<div><slot /></div>' },
        AppIcon: { template: '<svg />' },
        RouterLink: {
          props: ['to'],
          template: '<a :href="typeof to === \'string\' ? to : to.path"><slot /></a>',
        },
      },
    },
  })
  await flushPromises()
  await wrapper.vm.$nextTick()
  return wrapper
}

describe('管理员管理概览（AD01/AD76）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    contextState.termName = '2026 年秋季学期'
    usersAPI.list.mockImplementation(({ role }) => {
      if (role === 'student') return Promise.resolve({ data: { total: 61 } })
      if (role === 'teacher') return Promise.resolve({ data: { total: 5 } })
      return Promise.resolve({
        data: {
          total: 3,
          items: [
            { id: 907, real_name: '系统管理员' },
            { id: 843, real_name: '演示管理员' },
          ],
        },
      })
    })
    coursesAPI.list.mockResolvedValue({
      data: { total: 9, summary: { published: 8, draft: 1, archived: 0 } },
    })
    experimentsAPI.listModules.mockResolvedValue({
      data: { items: [], total: 6 },
    })
    adminPracticeAPI.listProblems.mockResolvedValue({
      data: { total: 331, summary: { published: 331 } },
    })
    adminPracticeAPI.listAppeals.mockResolvedValue({ data: { total: 2 } })
    adminPracticeAPI.getUsage.mockResolvedValue({
      data: {
        submissions_today: 128,
        ai_tokens_used: 24600,
        ai_budget_tokens: 80000,
        ai_amount_used: 0.25,
        queue: { queued: 2, running: 3, max_concurrent: 4 },
      },
    })
    aiGradingAPI.listGrades.mockResolvedValue({ data: { total: 21 } })
    aiGradingAPI.getStatus.mockResolvedValue({ data: { enabled: true, ready: true } })
    accountAPI.audit.mockResolvedValue({
      data: {
        total: 362,
        items: [
          {
            id: 2,
            actor_id: 907,
            action: 'practice.settings_updated',
            target_type: 'practice_settings',
            target_id: '1',
            reason: '管理员更新练习设置',
            changes: { grading_mode: 'ai' },
            created_at: '2026-10-26T15:55:32Z',
          },
          {
            id: 1,
            actor_id: 907,
            action: 'practice.settings_updated',
            target_type: 'practice_settings',
            target_id: '1',
            reason: '管理员更新练习设置',
            changes: { grading_mode: 'deterministic' },
            created_at: '2026-10-26T15:55:30Z',
          },
          {
            id: 3,
            actor_id: 843,
            action: 'offering.experiment.release',
            target_type: 'course_offering',
            target_id: '1',
            reason: null,
            changes: { entry_id: 879 },
            created_at: '2026-10-26T07:21:00Z',
          },
        ],
      },
    })
    client.get.mockResolvedValue({ data: { checks: { mysql: 'ok', redis: 'ok' } } })
  })

  it('展示学期、真实规模、待处理事项、运行状态、今日练习与最近变更', async () => {
    const wrapper = await mountPage()

    expect(wrapper.get('h1').text()).toBe('管理概览')
    expect(wrapper.text()).toContain('2026 年秋季学期')
    expect(wrapper.text()).toContain('全平台')
    expect(wrapper.text()).toContain('69')
    expect(wrapper.text()).toContain('331')
    expect(wrapper.text()).toContain('61 名学生')
    expect(wrapper.text()).toContain('5 名教师')
    expect(wrapper.text()).toContain('3 名管理员')
    expect(wrapper.text()).toContain('AI 评分待复核')
    expect(wrapper.text()).toContain('21 份')
    expect(wrapper.text()).toContain('练习成绩异议')
    expect(wrapper.text()).toContain('2 条')
    expect(wrapper.text()).toContain('课程草稿')
    expect(wrapper.text()).toContain('1 门')
    expect(wrapper.text()).toContain('2 次')
    expect(wrapper.text()).toContain('发布本班实验')
    expect(wrapper.text()).toContain('已就绪')
    expect(wrapper.text()).toContain('24,600 / 80,000 tokens')
    expect(wrapper.get('[role="progressbar"]').attributes('aria-valuenow')).toBe('31')
    expect(setPendingCountsMock).toHaveBeenCalledWith({ reviews: 21, appeals: 2, drafts: 1 })
  })

  it('待处理事项跳转精确筛选的 /admin 路由，不指向 /teacher', async () => {
    const wrapper = await mountPage()
    const rows = wrapper.findAll('.task-row')
    expect(rows).toHaveLength(3)

    await rows[0].trigger('click')
    expect(pushMock).toHaveBeenLastCalledWith('/admin/ai-grading?status=review_required')

    await rows[1].trigger('click')
    expect(pushMock).toHaveBeenLastCalledWith('/admin/practice/appeals?status=pending')

    await rows[2].trigger('click')
    expect(pushMock).toHaveBeenLastCalledWith('/admin/courses?status=draft')

    const hrefs = wrapper.findAll('a').map(a => a.attributes('href'))
    expect(hrefs.some(h => h?.startsWith('/teacher'))).toBe(false)
    expect(hrefs).toContain('/admin/account-security')
    expect(hrefs).toContain('/admin/practice/usage')
    expect(hrefs).toContain('/admin/practice/settings')
  })

  it('部分接口失败时仅影响对应区块并显示「未知」与重试，不伪造 0 也不清空整页', async () => {
    client.get.mockRejectedValueOnce(new Error('ready down'))
    adminPracticeAPI.listAppeals.mockRejectedValueOnce(new Error('appeals down'))
    adminPracticeAPI.getUsage.mockRejectedValueOnce(new Error('usage down'))

    const wrapper = await mountPage()
    expect(wrapper.get('h1').text()).toBe('管理概览')
    expect(wrapper.text()).toContain('69')
    expect(wrapper.text()).toContain('21 份')
    expect(wrapper.get('.adm-section-attention').text()).toContain('练习成绩异议 统计暂不可用')
    expect(wrapper.findAll('.task-row')[1].text()).toContain('未知')
    expect(wrapper.get('.adm-section-health').text()).toContain('核心服务健康检查暂不可用')
    expect(wrapper.get('.adm-section-health').text()).toContain('未知')
    expect(wrapper.get('.adm-section-usage').text()).toContain('练习用量与评测队列读取失败')

    // 重试健康检查区块后恢复
    client.get.mockResolvedValueOnce({ data: { checks: { mysql: 'ok', redis: 'ok' } } })
    await wrapper.get('.adm-section-health .adm-block-error button').trigger('click')
    await flushPromises()
    expect(wrapper.find('.adm-section-health .adm-block-error').exists()).toBe(false)
    expect(wrapper.get('.adm-section-health').text()).toContain('在线')
  })

  it('审计接口失败时显示失败态，而不是“暂无变更记录”', async () => {
    accountAPI.audit.mockRejectedValueOnce(new Error('audit unavailable'))
    const wrapper = await mountPage()
    expect(wrapper.text()).toContain('暂无法读取变更记录')
    expect(wrapper.text()).not.toContain('暂无变更记录')
  })

  it('运维、教务与 AI 治理审计动作显示中文标题并链接到对应管理页', async () => {
    accountAPI.audit.mockResolvedValue({
      data: {
        total: 4,
        items: [
          { id: 11, actor_id: 907, action: 'ops.alert.acknowledge', target_type: 'alert', target_id: '3', reason: null, created_at: '2026-10-26T08:00:00Z' },
          { id: 12, actor_id: 907, action: 'term.reopen', target_type: 'term', target_id: '1', reason: null, created_at: '2026-10-26T07:00:00Z' },
          { id: 13, actor_id: 907, action: 'ai.bill.reconcile', target_type: 'ai_bill', target_id: '1', reason: null, created_at: '2026-10-26T06:00:00Z' },
          { id: 14, actor_id: 907, action: 'custom.unknown', target_type: 'x', target_id: '1', reason: null, created_at: '2026-10-26T05:00:00Z' },
        ],
      },
    })
    const wrapper = await mountPage()
    const audit = wrapper.get('.adm-section-audit')
    expect(audit.text()).toContain('确认告警')
    expect(audit.text()).toContain('重新开放学期')
    expect(audit.text()).toContain('核销 AI 账单')
    expect(audit.text()).toContain('其他管理操作（custom.unknown）')
    const hrefs = audit.findAll('a').map(a => a.attributes('href'))
    expect(hrefs).toContain('/admin/alerts')
    expect(hrefs).toContain('/admin/academics')
    expect(hrefs).toContain('/admin/ai-governance')
    wrapper.unmount()
  })
})
