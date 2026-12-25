import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  getQuestions: vi.fn(),
  myProgress: vi.fn(),
  submit: vi.fn(),
  getResult: vi.fn(),
  sampleRun: vi.fn(),
  showToast: vi.fn(),
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { id: '536' }, path: '/student/assignments/536' }),
  useRouter: () => ({ push: vi.fn() }),
  onBeforeRouteLeave: vi.fn(),
  onBeforeRouteUpdate: vi.fn(),
}))
vi.mock('../../../api/assignments.js', () => ({ assignmentsAPI: mocks }))
vi.mock('../../../api/judge.js', () => ({ judgeAPI: mocks }))
vi.mock('../../../stores/app.js', () => ({ useAppStore: () => ({ showToast: mocks.showToast }) }))

import AssignmentDetailView from '../AssignmentDetailView.vue'
import QuestionPreviewDialog from '../../../components/question-editor/QuestionPreviewDialog.vue'

const SHARED_MARKDOWN = [
  '## 题目背景',
  '',
  '实现函数 `compute_stats(values)`，满足以下要求：',
  '',
  '- 忽略非法空值',
  '- 返回字典格式的统计结果',
  '',
  '注意事项第一行  ',
  '注意事项第二行',
  '',
  '```python',
  'def compute_stats(values):',
  '    return {"mean": sum(values) / len(values), "count": len(values)}',
  '```',
  '',
  '<script>window.__pwned = true</script>',
  '',
  '<img src="x" onerror="window.__pwned = true" alt="demo">',
].join('\n')

let wrapper

async function mountAssignment(questionOverrides = {}) {
  setActivePinia(createPinia())
  mocks.get.mockResolvedValue({
    data: { id: 536, course_id: 1, title: '项目模块作业', status: 'published' },
  })
  mocks.getQuestions.mockResolvedValue({
    data: {
      items: [
        {
          id: 901,
          title: '统计指标计算',
          description: SHARED_MARKDOWN,
          function_name: 'compute_stats',
          signature: 'def compute_stats(values: list[float]) -> dict:',
          starter_code: 'def compute_stats(values):\n    pass',
          public_cases: [
            { args: [[1, 2, 3]], expected: 6 },
            { args: [[10, -5, 5]], expected: 15 },
          ],
          grading_mode: 'legacy',
          ...questionOverrides,
        },
      ],
    },
  })
  mocks.myProgress.mockResolvedValue({ data: { items: [] } })
  wrapper = mount(AssignmentDetailView, {
    global: {
      plugins: [createPinia()],
      stubs: {
        AppLayout: { template: '<main><slot /></main>' },
      },
    },
  })
  await flushPromises()
  return wrapper
}

describe('AssignmentDetailView Markdown 渲染一致性 (S02 / T11) 与自测诊断 (S06)', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
  })

  it('S02 + T11：安全渲染题目 Markdown 并与教师端学生预览产出完全一致的 DOM', async () => {
    await mountAssignment()
    const studentDesc = wrapper.get('.problem-desc')
    expect(studentDesc.find('h2').text()).toBe('题目背景')
    expect(studentDesc.findAll('ul li').map((li) => li.text())).toEqual([
      '忽略非法空值',
      '返回字典格式的统计结果',
    ])
    expect(studentDesc.find('pre code').text()).toContain('def compute_stats(values):')
    expect(studentDesc.find('br').exists()).toBe(true)
    expect(studentDesc.text()).not.toContain('## 题目背景')
    expect(studentDesc.text()).not.toContain('```')
    expect(studentDesc.find('script').exists()).toBe(false)
    expect(studentDesc.find('[onerror]').exists()).toBe(false)

    // 跨端核验（T11）：对比教师端 QuestionPreviewDialog 渲染相同 Markdown 的 HTML
    const previewWrapper = mount(QuestionPreviewDialog, {
      props: {
        modelValue: true,
        assignmentTitle: '项目模块作业',
        published: true,
        question: {
          title: '统计指标计算',
          description: SHARED_MARKDOWN,
          signature: 'def compute_stats(values: list[float]) -> dict:',
          starter_code: 'def compute_stats(values):\n    pass',
          public_cases: [],
        },
      },
      global: {
        stubs: {
          TeacherDialog: { template: '<div class="dialog-stub"><slot /></div>' },
        },
      },
    })
    expect(studentDesc.element.innerHTML).toBe(previewWrapper.get('.preview-desc').element.innerHTML)
    previewWrapper.unmount()
  })

  it('S06：自测答案错误时展示失败公开样例的输入、预期输出、实际输出与通过率，并保留不计入正式成绩提示', async () => {
    mocks.sampleRun.mockResolvedValue({
      data: {
        status: 'wrong_answer',
        output: '1 failed',
        execution_time_ms: 42,
        tests_passed: 1,
        tests_total: 2,
        error_category: 'wrong_answer',
        error_message: '样例 #2 输出与预期不一致',
        cases: [
          { index: 1, passed: true, input: '[1, 2, 3]', expected: '6', actual: '6' },
          {
            index: 2,
            passed: false,
            input: '[10, -5, 5]',
            expected: '15',
            actual: '10',
            detail: '未过滤负数元素',
          },
        ],
      },
    })

    await mountAssignment()
    await wrapper.get('.btn-self-test').trigger('click')
    await flushPromises()

    const banner = wrapper.get('[data-testid="self-test-banner"]').text()
    expect(banner).toContain('答案错误')
    expect(banner).toContain('公开样例 1 / 2 通过')
    expect(banner).toContain('42 ms')

    const case1 = wrapper.get('[data-testid="self-test-case-1"]')
    expect(case1.text()).toContain('通过')

    const case2 = wrapper.get('[data-testid="self-test-case-2"]').text()
    expect(case2).toContain('答案不符')
    expect(case2).toContain('[10, -5, 5]')
    expect(case2).toContain('15')
    expect(case2).toContain('10')
    expect(case2).toContain('未过滤负数元素')

    expect(wrapper.text()).toContain('自测结果不会计入正式成绩')
    expect(wrapper.text()).toContain('隐藏测试用例仅在正式提交时评测')
  })

  it('S06：自测遇到语法错误、运行时异常或超时时展示清晰错误分类与诊断信息', async () => {
    await mountAssignment()

    // 1) 编译/语法错误
    mocks.sampleRun.mockResolvedValueOnce({
      data: {
        status: 'compile_error',
        output: '语法错误（第 1 行）：expected ":"',
        execution_time_ms: 0,
        tests_passed: 0,
        tests_total: 2,
        error_category: 'compile_error',
        error_message: '语法错误（第 1 行）：expected ":"',
        cases: [],
      },
    })
    await wrapper.get('.btn-self-test').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="self-test-banner"]').text()).toContain('编译 / 语法错误')
    expect(wrapper.get('[data-testid="self-test-error-message"]').text()).toContain('第 1 行')

    // 2) 运行时异常（逐例异常信息）
    mocks.sampleRun.mockResolvedValueOnce({
      data: {
        status: 'runtime_error',
        output: '',
        execution_time_ms: 19,
        tests_passed: 0,
        tests_total: 1,
        error_category: 'runtime_error',
        error_message: '样例 #1 运行错误（ZeroDivisionError）：division by zero',
        cases: [
          {
            index: 1,
            passed: false,
            input: '[]',
            expected: '0',
            actual: null,
            error_type: 'ZeroDivisionError',
            error_message: 'division by zero',
          },
        ],
      },
    })
    await wrapper.get('.btn-self-test').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="self-test-banner"]').text()).toContain('运行错误')
    expect(wrapper.get('[data-testid="self-test-case-1"]').text()).toContain('ZeroDivisionError: division by zero')

    // 3) 超时
    mocks.sampleRun.mockResolvedValueOnce({
      data: {
        status: 'time_limit_exceeded',
        output: '',
        execution_time_ms: 5000,
        tests_passed: 0,
        tests_total: 2,
        error_category: 'time_limit_exceeded',
        error_message: '代码执行超过时间限制（5 秒），请检查是否存在死循环或过高时间复杂度。',
        cases: [],
      },
    })
    await wrapper.get('.btn-self-test').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="self-test-banner"]').text()).toContain('执行超时')
    expect(wrapper.get('[data-testid="self-test-error-message"]').text()).toContain('死循环')
  })
})
