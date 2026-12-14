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
