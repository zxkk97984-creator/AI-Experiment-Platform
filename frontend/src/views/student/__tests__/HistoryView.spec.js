import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import HistoryView from '../HistoryView.vue'

const historyDetail = vi.hoisted(() => vi.fn())
vi.mock('../../../api/accountManagement.js', () => ({ accountAPI: { historyDetail } }))
vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal()),
  useRoute: () => ({ fullPath: '/student/history/exam/8', params: { kind: 'exam', id: '8' } }),
}))

it('提交详情将无后缀数据库时间视作 UTC，按本地时间显示到秒', async () => {
  const local = new Date(2031, 9, 11, 1, 15, 12)
  historyDetail.mockResolvedValue({ data: { kind: 'exam', submitted_at: local.toISOString().slice(0, -1) } })
  const wrapper = mount(HistoryView, {
    global: { stubs: { AppLayout: { template: '<main><slot /></main>' }, RouterLink: true } },
  })
  await flushPromises()
  expect(wrapper.get('.account-panel').text()).toContain('2031-10-11 01:15:12')
})

it.each([
  ['/student/feedback', '返回提交与反馈'],
  ['/student/experiments/17?offering_id=3', '返回对应任务'],
])('历史实验按服务端可返回位置显示链接 %s', async (target, label) => {
  historyDetail.mockResolvedValue({
    data: { kind: 'experiment', task_route: target, score: 0, score_visible: true, feedback: '请补充结果' },
  })
  const wrapper = mount(HistoryView, {
    global: {
      stubs: {
        AppLayout: { template: '<main><slot /></main>' },
        RouterLink: { props: ['to'], template: '<a :href="to"><slot /></a>' },
      },
    },
  })
  await flushPromises()
  expect(wrapper.get('a').attributes('href')).toBe(target)
  expect(wrapper.get('a').text()).toContain(label)
  expect(wrapper.get('.account-panel').text()).toContain('成绩：0')
  expect(wrapper.get('.account-panel').text()).toContain('请补充结果')
})

it('严格只读且拒绝不安全的外部返回路由', async () => {
  historyDetail.mockResolvedValue({
    data: { kind: 'assignment', entry_title: '二分查找', code: 'pass', score: 90, score_visible: false, task_route: 'https://evil.example/x' },
  })
  const wrapper = mount(HistoryView, {
    global: {
      stubs: {
        AppLayout: { template: '<main><slot /></main>' },
        RouterLink: { props: ['to'], template: '<a :href="to"><slot /></a>' },
      },
    },
  })
  await flushPromises()
  expect(wrapper.text()).toContain('只读')
  expect(wrapper.text()).toContain('成绩：尚未公开')
  expect(wrapper.text()).not.toContain('90')
  expect(wrapper.findAll('input, textarea, select')).toHaveLength(0)
  expect(wrapper.findAll('button, a').some(el => /重新提交|改分|编辑成绩/.test(el.text()))).toBe(false)
  expect(wrapper.get('a').attributes('href')).toBe('/student/exams')
})
