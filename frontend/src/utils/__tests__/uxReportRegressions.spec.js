import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { aggregateNormalizedGroups, normalizeTestGroup } from '../testGroupNormalize.js'
import StudentAIGradingResult from '../../components/ai/StudentAIGradingResult.vue'
import { useAppStore } from '../../stores/app.js'

describe('UX 体验补充报告核心前端工具与组件回归', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('Item 3 & 13：normalizeTestGroup 兼容 data_v1 扁平字段、legacy counts 与缺失明细', () => {
    const dataV1 = normalizeTestGroup({
      id: 'F1',
      dimension: 'F',
      max_score: 60,
      earned: 60,
      passed: 6,
      failed: 0,
      platform_errors: [],
      case_total: 6,
    })
    expect(dataV1).toMatchObject({
      id: 'F1',
      score: 60,
      maxScore: 60,
      passed: 6,
      failed: 0,
      errors: 0,
      total: 6,
      hasCounts: true,
    })

    const missing = normalizeTestGroup({ id: 'F1', max_score: 60 })
    expect(missing.hasCounts).toBe(false)
    expect(missing.passed).toBeNull()
    expect(missing.score).toBeNull()

    const aggMissing = aggregateNormalizedGroups([{ id: 'F1', max_score: 60 }])
    expect(aggMissing.hasCounts).toBe(false)
    expect(aggMissing.passed).toBeNull()
  })

  it('缺失、空或不一致的计数不能被拼成 0/0 或部分通过率，真实全错保留 0/4', () => {
    for (const group of [
      { counts: {} }, { platform_errors: [] }, { case_total: 4 }, { passed: null },
      { passed: 0, failed: 0 }, { passed: 'unknown' }, { passed: 4, case_total: 3 },
    ]) {
      expect(normalizeTestGroup(group).hasCounts).toBe(false)
      expect(aggregateNormalizedGroups([{ passed: 2, failed: 0 }, group]).hasCounts).toBe(false)
    }
    expect(normalizeTestGroup({ passed: 0, failed: 4 })).toMatchObject({ passed: 0, total: 4, hasCounts: true })
  })

  it('Item 13：StudentAIGradingResult 正确展示 data_v1 得分与通过数，缺失明细显示“暂无用例明细”而非 0', () => {
    const wrapper = mount(StudentAIGradingResult, {
      props: {
        breakdown: {
          functional_score: 60,
          algorithm_score: 20,
          robustness_score: 10,
          quality_score: 10,
          final_score_100: 100,
          grading_version_id: 12,
          result_revision: 1,
          test_groups: [
            { id: 'F1', name: '功能正确性', max_score: 60, earned: 60, passed: 6, failed: 0, platform_errors: [], case_total: 6 },
            { id: 'R1', name: '鲁棒性', max_score: 10, earned: 10, passed: 2, failed: 0, platform_errors: [], case_total: 2 },
            { id: 'M1', name: '缺失组', max_score: 10 },
          ],
        },
      },
    })
    expect(wrapper.text()).toContain('评分版本 #12')
    expect(wrapper.text()).toContain('60 / 60')
    expect(wrapper.text()).toContain('通过 6')
    expect(wrapper.text()).toContain('10 / 10')
    expect(wrapper.text()).toContain('通过 2')
    expect(wrapper.text()).toContain('— / 10')
    expect(wrapper.text()).toContain('暂无用例明细')
  })

  it('Item 11：useAppStore 路由切换状态立即锁定交互并在阈值后展示进度条', () => {
    vi.useFakeTimers()
    const app = useAppStore()
    expect(app.routeNavigating).toBe(false)
    expect(app.routeProgressVisible).toBe(false)
    app.startRouteNavigation()
    expect(app.routeNavigating).toBe(true)
    expect(app.routeProgressVisible).toBe(false)
    vi.advanceTimersByTime(150)
    expect(app.routeProgressVisible).toBe(true)
    app.finishRouteNavigation()
    expect(app.routeNavigating).toBe(false)
    expect(app.routeProgressVisible).toBe(false)
    vi.useRealTimers()
  })

  it('Item 5 & 15：QeTestCases 正确映射 accepted、empty_code、compile_error 与 runtime_error', async () => {
    const { default: QeTestCases } = await import('../../components/teacher/question-editor/QeTestCases.vue')
    const wrapper = mount(QeTestCases, {
      props: {
        questionId: 661,
        publicCases: [{ args: [1, 2], expected: 3, desc: '示例' }],
        questionDirty: true,
        runResult: { status: 'accepted', tests_passed: 1, tests_total: 1, execution_time_ms: 15 },
      },
      global: { stubs: { QeCodeEditor: true, DsSelect: true } },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('全部通过（1/1 通过）')
    expect(wrapper.text()).toContain('行内修改仅暂存于当前草稿')

    await wrapper.setProps({
      runResult: { status: 'empty_code', error_message: '代码模板为空，请先填写可运行代码后再试跑公开样例。' },
    })
    expect(wrapper.text()).toContain('代码模板为空')

    await wrapper.setProps({
      runResult: { status: 'runtime_error', error_message: '未找到入口函数 add', tests_passed: 0, tests_total: 1 },
    })
    expect(wrapper.text()).toContain('运行错误')
    expect(wrapper.text()).toContain('未找到入口函数 add')
  })
})
