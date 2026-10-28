import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const pushMock = vi.hoisted(() => vi.fn())

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: pushMock }),
}))

vi.mock('../../../stores/auth.js', () => ({
  useAuthStore: () => ({ user: { real_name: '系统管理员' } }),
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
vi.mock('../../../api/environments.js', () => ({
  environmentsAPI: { listProfiles: vi.fn() },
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
import { environmentsAPI } from '../../../api/environments.js'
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
          template: '<a :href="to"><slot /></a>',
        },
      },
    },
  })
  await flushPromises()
  await wrapper.vm.$nextTick()
  return wrapper
}

describe('管理员管理概览', () => {
  beforeEach(() => {
    vi.clearAllMocks()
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
      data: { items: [{ status: 'published' }, { status: 'published' }, { status: 'draft' }], total: 3 },
    })
    environmentsAPI.listProfiles.mockResolvedValue({
      data: [{ status: 'active' }, { status: 'active' }, { status: 'inactive' }],
    })
    adminPracticeAPI.listProblems.mockResolvedValue({
      data: { total: 331, summary: { published: 331 } },
    })
    adminPracticeAPI.listAppeals.mockResolvedValue({ data: { total: 0 } })
    adminPracticeAPI.getUsage.mockResolvedValue({
      data: {
        submissions_today: 3,
        ai_tokens_used: 10557,
        ai_amount_used: 0.10557,
        queue: { queued: 0, running: 0, max_concurrent: 2 },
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
            created_at: '2026-10-26T15:55:32',
          },
          {
            id: 1,
            actor_id: 907,
            action: 'practice.settings_updated',
            target_type: 'practice_settings',
            target_id: '1',
            reason: '管理员更新练习设置',
            changes: { grading_mode: 'deterministic' },
            created_at: '2026-10-26T15:55:30',
          },
          {
            id: 3,
            actor_id: 843,
            action: 'offering.experiment.release',
            target_type: 'course_offering',
            target_id: '1',
            reason: null,
            changes: { entry_id: 879 },
            created_at: '2026-10-26T07:21:00',
          },
        ],
      },
    })
    client.get.mockResolvedValue({ data: { checks: { mysql: 'ok', redis: 'ok' } } })
  })

  it('展示真实规模、待办、运行状态与最近变更', async () => {
    const wrapper = await mountPage()

    expect(wrapper.get('h1').text()).toBe('管理概览')
    expect(wrapper.text()).toContain('69')
    expect(wrapper.text()).toContain('331')
    expect(wrapper.text()).toContain('AI 评分待复核')
    expect(wrapper.text()).toContain('21')
    expect(wrapper.text()).toContain('练习设置已更新')
    expect(wrapper.text()).toContain('2 次')
    expect(wrapper.text()).toContain('发布课程实验')
    expect(wrapper.text()).toContain('AI 已就绪')
    expect(wrapper.findAll('.module-link')).toHaveLength(8)
    expect(wrapper.get('.module-link[href="/admin/practice/problems"]').text()).toContain('练习题库')
  })

  it('待办项可进入对应的管理页面', async () => {
    const wrapper = await mountPage()
    await wrapper.findAll('.task-row')[0].trigger('click')
    expect(pushMock).toHaveBeenCalledWith('/admin/ai-grading')
  })

  it('审计接口失败时显示失败态，而不是“暂无变更”', async () => {
    accountAPI.audit.mockRejectedValueOnce(new Error('audit unavailable'))
    const wrapper = await mountPage()
    expect(wrapper.text()).toContain('暂无法读取变更记录')
    expect(wrapper.text()).not.toContain('暂无变更记录')
  })
})
