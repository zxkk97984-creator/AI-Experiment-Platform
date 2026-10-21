import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))
vi.mock('../../../api/statistics.js', () => ({ statisticsAPI: { teacherGrades: vi.fn(() => Promise.resolve({ data: {
  average_score: 160, average_percentage: 80, pass_rate: 100,
  unclassified_count: 2,
  exams: [{ id: 1, title: '200分考试', average_score: 160, average_percentage: 80, pass_rate: 100 }],
} })) } }))
vi.mock('../../../stores/app.js', () => ({ useAppStore: () => ({ showToast: vi.fn() }) }))

import GradeStatisticsView from '../GradeStatisticsView.vue'

describe('跨考试成绩统计', () => {
  it('按百分制显示混合满分考试均分，并说明未知满分的排除', async () => {
    const wrapper = mount(GradeStatisticsView, { global: { stubs: { AppLayout: { template: '<div><slot /></div>' } } } })
    await flushPromises()
    expect(wrapper.text()).toContain('百分制均分')
    expect(wrapper.find('.metric-strip').text()).toContain('80.0')
    expect(wrapper.find('tbody').text()).toContain('80')
    expect(wrapper.text()).not.toContain('160')
    expect(wrapper.text()).toContain('2 份成绩满分未知')
  })
})
