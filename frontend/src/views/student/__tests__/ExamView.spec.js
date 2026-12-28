import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

const routeState = vi.hoisted(() => ({ leaveHook: null }))
const router = { push: vi.fn(), replace: vi.fn() }
vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { id: '3' } }),
  useRouter: () => router,
  onBeforeRouteLeave: vi.fn((hook) => { routeState.leaveHook = hook }),
  onBeforeRouteUpdate: vi.fn(),
  createRouter: vi.fn(() => ({ beforeEach: vi.fn(), afterEach: vi.fn(), beforeResolve: vi.fn(), push: vi.fn(), replace: vi.fn(), currentRoute: { value: { path: '/student/exams/3' } } })),
  createWebHistory: vi.fn(() => ({})),
}))

vi.mock('../../../api/exams.js', () => ({
  examsAPI: {
    getSession: vi.fn(), getQuestions: vi.fn(), saveAnswers: vi.fn(), submit: vi.fn(), start: vi.fn(), takeover: vi.fn(), sampleRun: vi.fn(),
  },
}))

const showToast = vi.hoisted(() => vi.fn())
vi.mock('../../../stores/app.js', () => ({ useAppStore: () => ({ showToast }) }))

import { examsAPI } from '../../../api/exams.js'
import ExamView from '../ExamView.vue'

const SERVER_NOW = '2026-08-12T04:00:00Z'
const QUESTIONS = [
  { id: 1, question_type: 'single_choice', prompt: '2 + 2 = ?', options: { A: '4', B: '5' }, points: 10 },
  { id: 2, question_type: 'fill_blank', prompt: '作者是 [[blank:blank1]]', points: 20 },
  { id: 3, question_type: 'code', prompt: '实现 add 函数', starter_code: 'def add(a, b):\n    pass', public_cases: [{ args: [1, 2], expected: 3 }], points: 30 },
]

function sessionFor(status, extra = {}) {
  const active = status === 'started'
  return {
    server_now: SERVER_NOW,
    can_write: active,
    takeover_required: false,
    exam: { id: 3, title: '期中考试', duration_minutes: 60, max_score: 60, student_status: active ? 'in_progress' : 'graded', ...extra.exam },
    submission: {
      id: 7, status, score: null, score_visible: false,
      expires_at: active ? '2026-08-12T04:10:00Z' : '2026-08-12T04:00:00Z',
      submitted_at: active ? null : SERVER_NOW, submission_reason: 'manual', ...extra.submission,
    },
    questions: active || extra.visibility?.questions ? (extra.questions || QUESTIONS) : [],
    saved_answers: extra.saved_answers || [],
    visibility: { score: false, questions: false, answers: false, review_released: false, ...extra.visibility },
    ...extra.access,
  }
}

async function mountExam(status, extra = {}) {
  examsAPI.getSession.mockResolvedValue({ data: sessionFor(status, extra) })
  const wrapper = mount(ExamView, { global: { stubs: { AppLayout: { template: '<div><slot /></div>' }, teleport: true } } })
  await flushPromises()
  return wrapper
}

describe('ExamView 安全状态与结果展示', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    localStorage.clear()
    sessionStorage.clear()
    routeState.leaveHook = null
    class IsolatedBroadcastChannel { postMessage() {} close() {} }
    vi.stubGlobal('BroadcastChannel', IsolatedBroadcastChannel)
    examsAPI.saveAnswers.mockImplementation((_examId, items) => Promise.resolve({
      data: { server_now: SERVER_NOW, results: items.map(item => ({ question_id: item.question_id, ok: true, version: 1 })) },
    }))
    examsAPI.sampleRun.mockResolvedValue({ data: { status: 'accepted', output: '1 passed', execution_time_ms: 12 } })
  })
  afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals() })

  it('待复核显示人工处理提示，不泄露系统细节', async () => {
    const wrapper = await mountExam('review_required')
    expect(wrapper.text()).toContain('已交卷，等待教师复核')
    expect(wrapper.text()).toContain('不会按 0 分计入')
    expect(wrapper.text()).not.toContain('system_error')
    wrapper.unmount()
  })

  it('浏览器存储写入失败时继续发送自动保存', async () => {
    vi.useFakeTimers()
    const wrapper = await mountExam('started')
    const storage = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('Storage full', 'QuotaExceededError')
    })
    try {
      await wrapper.get('input[name="q-1"]').setValue()
      await vi.advanceTimersByTimeAsync(801)
      expect(examsAPI.saveAnswers).toHaveBeenCalledWith(3, expect.arrayContaining([
        expect.objectContaining({ question_id: 1, selected_options: ['A'] }),
      ]), expect.anything(), expect.any(Array))
      expect(wrapper.text()).toContain('本机无法备份未同步的答案')
      expect(wrapper.text()).toContain('已保存')
    } finally {
      storage.mockRestore()
      wrapper.unmount()
    }
  })

  it('讲评开放后展示教师改分说明', async () => {
    const wrapper = await mountExam('graded', {
      visibility: { score: true, questions: true, answers: true, review_released: true },
      submission: { score: 55, score_visible: true },
      saved_answers: [
        { question_id: 1, score: 8, manual_score_reason: '学生部分正确', selected_options: ['A'] },
        { question_id: 2, score: 18, text_answers: { blank1: '函数名' } },
      ],
    })
    expect(wrapper.text()).toContain('教师改分说明')
    expect(wrapper.text()).toContain('学生部分正确')
    expect(wrapper.text()).toContain('教师改分后得分：8 / 10 分')
    expect(wrapper.findAll('.question-score').map(node => node.text())).toEqual([
      '本题得分 8 / 10 分',
      '本题得分 18 / 20 分',
    ])
    wrapper.unmount()
  })

  it('讲评开放后按题型展示选择题选项和编程题参考代码，而不是原始答案 JSON', async () => {
    const reviewQuestions = [
      {
        ...QUESTIONS[0],
        correct_answer: { correct: ['B'] },
      },
      {
        ...QUESTIONS[1],
        correct_answer: {
          blanks: [{ id: 'blank1', accepted_answers: ['函数名'], case_sensitive: false }],
        },
      },
      {
        ...QUESTIONS[2],
        correct_answer: {},
        reference_solution: 'def add(a, b):\n    return a + b',
      },
    ]
    const wrapper = await mountExam('graded', {
      visibility: { score: true, questions: true, answers: true, review_released: true },
      submission: { score: 55, score_visible: true },
      questions: reviewQuestions,
    })

    expect(wrapper.find('.review-options').text()).toContain('4')
    expect(wrapper.find('.review-options').text()).toContain('5')
    expect(wrapper.get('pre.review-code').text()).toContain('def add(a, b):')
    expect(wrapper.get('pre.review-code').text()).toContain('return a + b')
    expect(wrapper.findAll('.standard-answer')[1].text()).toContain('函数名')
    expect(wrapper.findAll('.standard-answer')[1].text()).not.toContain('blank1')
    expect(wrapper.text()).not.toContain('"correct"')
    expect(wrapper.text()).not.toContain('"blanks"')
    wrapper.unmount()
  })

  it('仅开放题目时仍展示选择题选项，但不标记正确答案', async () => {
    const wrapper = await mountExam('graded', {
      visibility: { score: true, questions: true, answers: false, review_released: true },
      questions: [{ ...QUESTIONS[0], correct_answer: { correct: ['B'] } }],
    })

    expect(wrapper.find('.review-options').text()).toContain('4')
    expect(wrapper.find('.review-options').text()).toContain('5')
    expect(wrapper.find('.review-option.correct').exists()).toBe(false)
    expect(wrapper.find('.standard-answer').exists()).toBe(false)
    wrapper.unmount()
  })

  it('成绩未公开时不把 null 渲染成 0 分', async () => {
    const wrapper = await mountExam('graded', { submission: { score: null, score_visible: false } })
    expect(wrapper.text()).toContain('成绩暂未开放')
    expect(wrapper.text()).not.toContain('0 / 30')
    wrapper.unmount()
  })

  it('总成绩未公开时不渲染逐题分数或教师改分理由', async () => {
    const wrapper = await mountExam('graded', {
      visibility: { score: false, questions: true, answers: true, review_released: true },
      submission: { score: null, score_visible: false },
      saved_answers: [{ question_id: 1, score: 8, manual_score_reason: '不应提前显示' }],
    })

    expect(wrapper.find('.question-score').exists()).toBe(false)
    expect(wrapper.find('.teacher-score-note').exists()).toBe(false)
    wrapper.unmount()
  })

  it('成绩公开时使用服务端 max_score', async () => {
    const wrapper = await mountExam('graded', { submission: { score: 25, score_visible: true }, visibility: { score: true } })
    expect(wrapper.text()).toContain('25 / 60 分')
    wrapper.unmount()
  })

  it('进行中恢复题目并安全渲染填空输入框', async () => {
    const wrapper = await mountExam('started')
    expect(wrapper.find('.workspace').exists()).toBe(true)
    expect(wrapper.find('input[aria-label="填空 blank1"]').exists()).toBe(true)
    expect(wrapper.html()).not.toContain('v-html')
    wrapper.unmount()
  })

  it('缺少设备 Cookie 时显示接管要求并保持只读', async () => {
    vi.useFakeTimers()
    const wrapper = await mountExam('started', { access: { can_write: false, takeover_required: true } })
    expect(wrapper.text()).toContain('本设备需要重新验证')
    expect(wrapper.findAll('input, textarea').every(node => node.element.disabled)).toBe(true)
    expect(wrapper.get('.submit-button').element.disabled).toBe(true)
    await wrapper.get('input[type="radio"]').trigger('change')
    await vi.advanceTimersByTimeAsync(2000)
    await flushPromises()
    expect(examsAPI.saveAnswers).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('密码接管由浏览器 Cookie 保存凭证，不写入 localStorage', async () => {
    const wrapper = await mountExam('started', { access: { can_write: false, takeover_required: true } })
    examsAPI.takeover.mockResolvedValue({
      data: { submission: { write_generation: 2 }, can_write: true, takeover_required: false },
    })
    examsAPI.getSession.mockResolvedValueOnce({
      data: sessionFor('started', {
        submission: { write_generation: 2 },
        access: { can_write: true, takeover_required: false },
      }),
    })
    await wrapper.get('.integrity-banner button').trigger('click')
    await wrapper.get('[data-testid="takeover-password"]').setValue('Passw0rd!')
    await wrapper.get('[data-testid="takeover-confirm"]').trigger('click')
    await flushPromises()

    expect(examsAPI.takeover).toHaveBeenCalledWith(3, {
      current_password: 'Passw0rd!',
      expected_write_generation: 1,
      device_id: expect.any(String),
    })
    expect(localStorage.getItem('exam-device-token:3:7')).toBeNull()
    expect(wrapper.get('input[type="radio"]').element.disabled).toBe(false)
    wrapper.unmount()
  })

  it('答案变更在 800ms 防抖后走批量保存并携带版本', async () => {
    vi.useFakeTimers()
    const wrapper = await mountExam('started')
    await wrapper.get('input[type="radio"]').trigger('change')
    await vi.advanceTimersByTimeAsync(801)
    await flushPromises()
    expect(examsAPI.saveAnswers).toHaveBeenCalledWith(
      3,
      [expect.objectContaining({ question_id: 1, selected_options: ['A'], expected_version: 0 })],
      1,
      [],
    )
    wrapper.unmount()
  })

  it('保存被判定为 DEVICE_SUPERSEDED 时停止写入并给出换机提示', async () => {
    vi.useFakeTimers()
    examsAPI.saveAnswers.mockImplementationOnce(() => Promise.reject({
      response: { status: 409, data: { detail: { code: 'DEVICE_SUPERSEDED' } } },
    }))
    const wrapper = await mountExam('started')
    await wrapper.get('input[type="radio"]').trigger('change')
    await vi.advanceTimersByTimeAsync(801)
    await flushPromises()
    expect(wrapper.text()).toContain('本设备已失去答题写入权限')
    // S53: 失去权限后移除可编辑输入控件，并立即停止自动保存、监考事件与自动交卷
    expect(wrapper.find('input[type="radio"]').exists()).toBe(false)
    expect(wrapper.find('textarea.code-editor').exists()).toBe(false)
    expect(wrapper.find('.submit-button').exists()).toBe(false)
    examsAPI.saveAnswers.mockClear()
    examsAPI.saveAnswers.mockResolvedValue({ data: { server_now: SERVER_NOW, results: [] } })
    wrapper.vm.stageAnswer(1, ['B'])
    window.dispatchEvent(new Event('blur'))
    window.dispatchEvent(new Event('focus'))
    await wrapper.vm.submitExam({ forced: true })
    await vi.advanceTimersByTimeAsync(12_000)
    await flushPromises()
    expect(examsAPI.saveAnswers).not.toHaveBeenCalled()
    expect(examsAPI.submit).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('切屏回到页面后把 blur/focus 事件与答案合并上报', async () => {
    vi.useFakeTimers()
    const wrapper = await mountExam('started')
    await wrapper.get('input[type="radio"]').trigger('change')
    Object.defineProperty(document, 'hidden', { value: true, configurable: true })
    window.dispatchEvent(new Event('blur'))
    await vi.advanceTimersByTimeAsync(5)
    Object.defineProperty(document, 'hidden', { value: false, configurable: true })
    window.dispatchEvent(new Event('focus'))
    await vi.advanceTimersByTimeAsync(801)
    await flushPromises()
    const events = examsAPI.saveAnswers.mock.calls.at(-1)?.[3]
    expect(events.map(event => event.kind)).toEqual(['blur', 'focus'])
    expect(events[1].duration_ms).toBeGreaterThanOrEqual(0)
    wrapper.unmount()
  })

  it('判断题渲染 T/F 两个选项并按原选项键提交', async () => {
    vi.useFakeTimers()
    const wrapper = await mountExam('started', { questions: [
      { id: 9, question_type: 'true_false', prompt: 'Python 的 list 可变', options: null, points: 10 },
    ] })
    expect(wrapper.text()).toContain('判断题')
    const inputs = wrapper.findAll('input[type="radio"]')
    expect(inputs).toHaveLength(2)
    await inputs[0].setValue()
    await vi.advanceTimersByTimeAsync(801)
    await flushPromises()
    expect(examsAPI.saveAnswers).toHaveBeenCalledWith(
      3,
      [expect.objectContaining({ question_id: 9, selected_options: ['T'] })],
      1,
      [],
    )
    wrapper.unmount()
  })

  it('考试页展示监考与隐私告知，并声明不自动扣分', async () => {
    const wrapper = await mountExam('started')
    expect(wrapper.text()).toContain('监考记录说明')
    expect(wrapper.text()).toContain('不会自动认定作弊，也不会自动扣分')
    expect(wrapper.text()).toContain('统一时间交卷')
    wrapper.unmount()
  })

  it('刷新后若剩余不足一分钟立即提醒，并在 3 秒后关闭', async () => {
    vi.useFakeTimers()
    const wrapper = await mountExam('started', { submission: { expires_at: '2026-08-12T04:00:50Z' } })
    expect(wrapper.find('.minute-warning').exists()).toBe(true)
    await vi.advanceTimersByTimeAsync(3001)
    expect(wrapper.find('.minute-warning').exists()).toBe(false)
    wrapper.unmount()
  })

  it('倒计时兼容顶层 expires_at，并随服务器时钟递减', async () => {
    vi.useFakeTimers()
    const payload = sessionFor('started', { submission: { expires_at: null } })
    payload.expires_at = '2026-08-12T04:10:00Z'
    examsAPI.getSession.mockResolvedValue({ data: payload })
    const wrapper = mount(ExamView, { global: { stubs: { AppLayout: { template: '<div><slot /></div>' }, teleport: true } } })
    await flushPromises()
    expect(wrapper.get('.timer strong').text()).toBe('00:10:00')
    await vi.advanceTimersByTimeAsync(1000)
    expect(wrapper.get('.timer strong').text()).toBe('00:09:59')
    wrapper.unmount()
  })

  it('把后端无时区的考试截止时间按 UTC 解析', async () => {
    vi.useFakeTimers()
    const wrapper = await mountExam('started', {
      submission: { expires_at: '2026-08-12T04:10:00' },
    })
    expect(wrapper.get('.timer strong').text()).toBe('00:10:00')
    wrapper.unmount()
  })

  it.each([
    ['unified', '2026-08-12T04:05:00Z', '作答最多 60 分钟，最迟'],
    ['per_student', '2026-08-12T04:05:00Z', '完整 60 分钟'],
    ['unified', null, '完整 60 分钟'],
  ])('开考前和确认框一致说明 %s 模式的时长限制（结束时间 %s）', async (timingMode, endAt, expected) => {
    const wrapper = await mountExam(null, {
      exam: { student_status: 'ready', timing_mode: timingMode, end_at: endAt },
      access: { submission: null },
    })
    try {
      expect(wrapper.get('.start-panel p').text()).toContain(expected)
      await wrapper.get('.start-button').trigger('click')
      expect(wrapper.get('[role="dialog"]').text()).toContain(expected)
      expect(examsAPI.start).not.toHaveBeenCalled()
    } finally {
      wrapper.unmount()
    }
  })

  it('未来 started 的异常数据不展示答题界面和倒计时', async () => {
    const wrapper = await mountExam('started', {
      exam: { student_status: 'scheduled' },
      submission: { expires_at: '2026-09-19T10:22:00Z' },
    })
    expect(wrapper.find('.timer').exists()).toBe(false)
    expect(wrapper.find('.workspace').exists()).toBe(false)
    expect(wrapper.text()).toContain('考试尚未开始')
    wrapper.unmount()
  })

  it('退出考试界面后重进按服务器时间继续倒计时，不暂停', async () => {
    vi.useFakeTimers()
    const firstPayload = sessionFor('started')
    examsAPI.getSession.mockResolvedValue({ data: firstPayload })
    const first = mount(ExamView, { global: { stubs: { AppLayout: { template: '<div><slot /></div>' }, teleport: true } } })
    await flushPromises()
    expect(first.get('.timer strong').text()).toBe('00:10:00')
    first.unmount()

    const secondPayload = sessionFor('started')
    secondPayload.server_now = '2026-08-12T04:05:00Z'
    secondPayload.exam.server_now = secondPayload.server_now
    secondPayload.submission.expires_at = '2026-08-12T04:10:00Z'
    examsAPI.getSession.mockResolvedValue({ data: secondPayload })
    const second = mount(ExamView, { global: { stubs: { AppLayout: { template: '<div><slot /></div>' }, teleport: true } } })
    await flushPromises()
    expect(second.get('.timer strong').text()).toBe('00:05:00')
    second.unmount()
  })

  it('starter code 不算已完成，运行当前版本后才标记编程题完成', async () => {
    const wrapper = await mountExam('started')
    const codeNav = wrapper.get('.exam-sidebar nav button:nth-child(3)')
    expect(codeNav.classes()).not.toContain('answered')
    expect(wrapper.get('[data-action="run-code-3"]').text()).toContain('运行自测')
    await wrapper.get('[data-action="run-code-3"]').trigger('click')
    await flushPromises()
    expect(codeNav.classes()).toContain('answered')
    wrapper.unmount()
  })

  it('未完成题目时退出，显示暂存提示并仅在确认后离开', async () => {
    const wrapper = await mountExam('started')
    const next = vi.fn()
    routeState.leaveHook({ fullPath: '/student/exams' }, {}, next)
    await wrapper.vm.$nextTick()
    expect(next).toHaveBeenCalledWith(false)
    expect(wrapper.text()).toContain('当前尚有未完成的题目，退出将暂存题目')
    expect(wrapper.get('.confirm-actions .btn-primary').text()).toBe('确定')
    await wrapper.get('.confirm-actions .btn-ghost').trigger('click')
    expect(router.push).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('未完成题目时交卷，显示明确风险提示', async () => {
    const wrapper = await mountExam('started')
    await wrapper.get('.submit-button').trigger('click')
    expect(wrapper.text()).toContain('当前尚有未完成的题目，确定交卷吗')
    expect(wrapper.get('.confirm-actions .btn-danger-solid').text()).toBe('确定')
    expect(wrapper.get('.confirm-actions .btn-ghost').text()).toBe('取消')
    wrapper.unmount()
  })
})

describe('ExamView 考试交互回归（批次二）', () => {
  function deferred() {
    let resolve
    const promise = new Promise((res) => { resolve = res })
    return { promise, resolve }
  }

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    localStorage.clear()
    sessionStorage.clear()
    routeState.leaveHook = null
    class IsolatedBroadcastChannel { postMessage() {} close() {} }
    vi.stubGlobal('BroadcastChannel', IsolatedBroadcastChannel)
    examsAPI.saveAnswers.mockImplementation((_examId, items) => Promise.resolve({
      data: { server_now: SERVER_NOW, results: items.map(item => ({ question_id: item.question_id, ok: true, version: 1 })) },
    }))
    examsAPI.sampleRun.mockResolvedValue({ data: { status: 'accepted', output: '1 passed', execution_time_ms: 12 } })
  })
  afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals() })

  it('活动期间会话同步不覆盖本地答案、版本与当前题', async () => {
    examsAPI.getSession.mockImplementation(() => Promise.resolve({ data: sessionFor('started') }))
    const wrapper = mount(ExamView, { global: { stubs: { AppLayout: { template: '<div><slot /></div>' }, teleport: true } } })
    await flushPromises()

    const codeArea = wrapper.get('textarea.code-editor')
    await codeArea.setValue('def add(a, b):\n    return a + b  # 本地草稿')
    expect(wrapper.vm.answers[3]).toContain('本地草稿')

    // 服务器返回的是另一份答案与更高版本号：同步只更新元数据
    examsAPI.getSession.mockImplementation(() => Promise.resolve({
      data: sessionFor('started', {
        saved_answers: [{ question_id: 3, version: 9, code_answer: '服务器旧答案' }],
      }),
    }))
    window.dispatchEvent(new Event('focus'))
    await flushPromises()
    await flushPromises()

    expect(wrapper.vm.answers[3]).toContain('本地草稿')
    expect(wrapper.vm.answers[3]).not.toContain('服务器旧答案')
    expect(wrapper.vm.versions[3] ?? 0).toBeLessThan(9)
    expect(wrapper.vm.currentQuestion).toBe(1)
    wrapper.unmount()
  })

  it('保存串行化：同一时刻最多一个在途请求，保存期间的新编辑进入下一批', async () => {
    vi.useFakeTimers()
    const first = deferred()
    examsAPI.saveAnswers.mockImplementationOnce(() => first.promise)
    examsAPI.getSession.mockImplementation(() => Promise.resolve({ data: sessionFor('started') }))
    const wrapper = mount(ExamView, { global: { stubs: { AppLayout: { template: '<div><slot /></div>' }, teleport: true } } })
    await vi.advanceTimersByTimeAsync(0)
    await flushPromises()

    await wrapper.get('textarea.code-editor').setValue('第一次编辑')
    await vi.advanceTimersByTimeAsync(900)          // 触发 debounce → 第一个请求在途
    expect(examsAPI.saveAnswers).toHaveBeenCalledTimes(1)

    await wrapper.get('textarea.code-editor').setValue('第二次编辑')
    await vi.advanceTimersByTimeAsync(900)          // 新编辑继续排队，不得并发
    expect(examsAPI.saveAnswers).toHaveBeenCalledTimes(1)
    await wrapper.vm.$nextTick()
    expect(wrapper.vm.saveState).toBe('saving')
    expect(wrapper.text()).toContain('保存中')

    first.resolve({ data: { server_now: SERVER_NOW, results: [{ question_id: 3, ok: true, version: 1 }] } })
    await flushPromises()
    await vi.advanceTimersByTimeAsync(900)
    await flushPromises()

    expect(examsAPI.saveAnswers).toHaveBeenCalledTimes(2)
    const secondPayload = examsAPI.saveAnswers.mock.calls[1][1]
    expect(secondPayload[0].code_answer).toContain('第二次编辑')
    wrapper.unmount()
  })

  it('批量保存中部分失败：保留草稿、停止本次 drain，不影响其他可保存题', async () => {
    examsAPI.getSession.mockImplementation(() => Promise.resolve({ data: sessionFor('started') }))
    examsAPI.saveAnswers.mockImplementation((_examId, items) => Promise.resolve({
      data: {
        server_now: SERVER_NOW,
        results: items.map(item => item.question_id === 1
          ? { question_id: 1, ok: false, code: 'SAVE_FAILED', message: '保存失败' }
          : { question_id: item.question_id, ok: true, version: 1 }),
      },
    }))
    const wrapper = mount(ExamView, { global: { stubs: { AppLayout: { template: '<div><slot /></div>' }, teleport: true } } })
    await flushPromises()

    await wrapper.get('input[name="q-1"]').setValue()
    const radio = wrapper.get('input[name="q-1"]')
    await radio.trigger('change')
    await flushPromises()
    await wrapper.get('textarea.code-editor').setValue('代码答案')
    await new Promise(resolve => setTimeout(resolve, 900))
    await flushPromises()

    // 失败题保留草稿（仍处于待保存状态），成功题已清除
    expect(wrapper.vm.pending[1]).toBeDefined()
    expect(wrapper.vm.pending[3]).toBeUndefined()
    expect(wrapper.text()).toContain('保存失败')
    wrapper.unmount()
  })

  it('版本冲突展示本地与服务器答案，由学生明确选择', async () => {
    examsAPI.getSession.mockImplementation(() => Promise.resolve({
      data: sessionFor('started', {
        saved_answers: [{ question_id: 1, version: 5, selected_options: ['B'] }],
      }),
    }))
    examsAPI.saveAnswers.mockImplementation((_examId, items) => Promise.resolve({
      data: {
        server_now: SERVER_NOW,
        results: items.map(item => item.question_id === 1
          ? { question_id: 1, ok: false, code: 'ANSWER_VERSION_CONFLICT', message: '答案已在其他页面更新' }
          : { question_id: item.question_id, ok: true, version: 1 }),
      },
    }))
    const wrapper = mount(ExamView, { global: { stubs: { AppLayout: { template: '<div><slot /></div>' }, teleport: true } } })
    await flushPromises()

    const radios = wrapper.findAll('input[name="q-1"]')
    await radios[0].trigger('change')                 // 本地选择 A
    await new Promise(resolve => setTimeout(resolve, 900))
    await flushPromises()
    await flushPromises()

    expect(wrapper.find('[data-testid="conflict-local"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="conflict-server"]').text()).toContain('B')
    expect(wrapper.get('[data-testid="conflict-local"]').text()).toContain('A')

    await wrapper.get('[data-testid="conflict-use-server"]').trigger('click')
    await flushPromises()
    expect(wrapper.vm.answers[1]).toEqual(['B'])
    expect(wrapper.vm.versions[1]).toBe(5)
    expect(wrapper.find('[data-testid="conflict-local"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('倒计时到零且服务器已延时：恢复编辑且不交卷', async () => {
    let calls = 0
    examsAPI.getSession.mockImplementation(() => {
      calls += 1
      if (calls === 1) {
        return Promise.resolve({ data: sessionFor('started', {
          submission: { expires_at: SERVER_NOW },   // 本地看到的旧截止已到
        }) })
      }
      return Promise.resolve({ data: sessionFor('started', {
        submission: { expires_at: '2026-08-12T05:00:00Z' },   // 教师已延时
      }) })
    })
    const wrapper = mount(ExamView, { global: { stubs: { AppLayout: { template: '<div><slot /></div>' }, teleport: true } } })
    await flushPromises()
    await flushPromises()

    expect(examsAPI.submit).not.toHaveBeenCalled()
    expect(wrapper.get('textarea.code-editor').attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })

  it('离线到点：锁定并保留草稿，不依据旧截止自动交卷', async () => {
    vi.stubGlobal('navigator', { onLine: false })
    let calls = 0
    examsAPI.getSession.mockImplementation(() => {
      calls += 1
      if (calls === 1) {
        return Promise.resolve({ data: sessionFor('started', { submission: { expires_at: SERVER_NOW } }) })
      }
      return Promise.reject(new Error('offline'))
    })
    const wrapper = mount(ExamView, { global: { stubs: { AppLayout: { template: '<div><slot /></div>' }, teleport: true } } })
    await flushPromises()
    await flushPromises()

    expect(examsAPI.submit).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('答案草稿已保留在本机')
    expect(wrapper.text()).toContain('立即尝试交卷')
    wrapper.unmount()
  })

  it('题号导航使用内部滚动容器，交卷入口保持可见', async () => {
    const wrapper = await mountExam('started', { questions: QUESTIONS })
    expect(wrapper.get('nav.question-nav').exists()).toBe(true)
    expect(wrapper.find('.submit-button').exists()).toBe(true)
    // 容器类名固定，布局由 CSS（overflow-y:auto + min-height:0）保证
    expect(wrapper.get('aside.exam-sidebar').exists()).toBe(true)
    wrapper.unmount()
  })
})


// ─────────────────────────────────────────────────────────────
// A07 / A18 回归：批量响应先校验、冲突逐题排队、联网后延时解锁
// ─────────────────────────────────────────────────────────────

describe('ExamView 批量响应校验与冲突排队', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    localStorage.clear()
  })

  // 关闭上一例的 BroadcastChannel，避免其把下一例标成只读副标签页。
  let activeWrapper
  afterEach(() => activeWrapper?.unmount())
  async function mountActive(extra = {}) {
    activeWrapper = await mountExam('started', extra)
    return activeWrapper
  }

  async function stageChoice(wrapper, questionId, option = 'A') {
    // 选择题：勾选第 option 个单选（真实模板是 radio + @change）
    const radios = wrapper.findAll(`input[name="q-${questionId}"]`)
    await radios[option.charCodeAt(0) - 65].setValue(true)
    await flushPromises()
  }


  it('重复结果整批不应用：草稿与版本保持不变', async () => {
    const wrapper = await mountActive()
    examsAPI.saveAnswers.mockResolvedValue({
      data: { server_now: SERVER_NOW, results: [
        { question_id: 1, ok: true, version: 1 },
        { question_id: 1, ok: true, version: 2 },
      ] },
    })
    await stageChoice(wrapper, 1)
    await wrapper.vm.flushPending()
    await flushPromises()

    // 重复响应 → 视为整批失败，不清草稿、不推进版本
    expect(wrapper.vm.saveState).toBe('error')
    expect(Object.keys(wrapper.vm.pending).length).toBeGreaterThan(0)
    expect(wrapper.vm.versions[1] ?? 0).toBe(0)
  })

  it('批量响应校验：重复/缺失/未知题目/畸形一律整批拒绝', async () => {
    const wrapper = await mountActive()
    const entries = [[1, ['A']], [3, 'code']]
    expect(wrapper.vm.validateBatchResults([
      { question_id: 1, ok: true, version: 1 },
      { question_id: 1, ok: true, version: 2 },
    ], entries)).toEqual({ ok: false, reason: 'duplicate' })
    expect(wrapper.vm.validateBatchResults([
      { question_id: 1, ok: true, version: 1 },
    ], entries).reason).toBe('missing-results')
    expect(wrapper.vm.validateBatchResults([
      { question_id: 1, ok: true, version: 1 },
      { question_id: 99, ok: true, version: 1 },
    ], entries).reason).toBe('unknown-question')
    expect(wrapper.vm.validateBatchResults([
      { question_id: 1, ok: true, version: 1 },
      { question_id: 3, version: 1 },
    ], entries).reason).toBe('malformed')
    expect(wrapper.vm.validateBatchResults(null, entries).reason).toBe('missing-results')
    const ok = wrapper.vm.validateBatchResults([
      { question_id: 1, ok: true, version: 2 },
      { question_id: 3, ok: false, code: 'ANSWER_VERSION_CONFLICT' },
    ], entries)
    expect(ok.ok).toBe(true)
    expect(ok.results.map(item => item.question_id)).toEqual([1, 3])
  })

  it('同批两题冲突时逐题排队展示，处理完第一题出现第二题', async () => {
    const wrapper = await mountActive()
    examsAPI.getSession.mockResolvedValue({
      data: sessionFor('started', { saved_answers: [
        { question_id: 1, version: 3, selected_options: ['B'] },
        { question_id: 3, version: 4, code_answer: '服务器旧代码' },
      ] }),
    })
    await wrapper.vm.openConflict(1)
    await wrapper.vm.openConflict(3)
    await flushPromises()

    expect(wrapper.vm.conflict?.questionId).toBe(1)
    expect(wrapper.vm.conflictQueue.length).toBe(2)
    expect(wrapper.vm.conflicted.size).toBe(2)

    wrapper.vm.resolveConflict('server')
    await flushPromises()
    expect(wrapper.vm.conflict?.questionId).toBe(3), '处理完第一题必须出现第二题（不再永久 blocked）'
    expect(wrapper.vm.conflicted.has(3)).toBe(true)

    wrapper.vm.resolveConflict('server')
    await flushPromises()
    expect(wrapper.vm.conflict).toBe(null)
    expect(wrapper.vm.conflicted.size).toBe(0)
  })

  it('离线到点后联网同步确认已延时 → 解锁并恢复编辑', async () => {
    const wrapper = await mountActive()
    // 模拟离线到点：本地时间归零
    wrapper.vm.locked = true
    wrapper.vm.expiredHandled = true
    examsAPI.getSession.mockResolvedValue({
      data: sessionFor('started', { submission: { expires_at: '2026-08-12T04:30:00Z' } }),
    })
    window.dispatchEvent(new Event('online'))
    await flushPromises()
    await flushPromises()
    expect(wrapper.vm.locked).toBe(false), '教师延时后必须解除锁定'
    expect(wrapper.vm.expiredHandled).toBe(false)
  })

  it('联网同步若服务器已收卷则保持锁定', async () => {
    const wrapper = await mountActive()
    wrapper.vm.locked = true
    wrapper.vm.expiredHandled = true
    examsAPI.getSession.mockResolvedValue({ data: sessionFor('submitted') })
    window.dispatchEvent(new Event('online'))
    await flushPromises()
    await flushPromises()
    expect(wrapper.vm.locked).toBe(true)
  })
})

// ─────────────────────────────────────────────────────────────
// 到时自动交卷：失败重试有上限，离线或成功后立即停止
// ─────────────────────────────────────────────────────────────

describe('ExamView 到时自动交卷重试', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    localStorage.clear()
    sessionStorage.clear()
    class IsolatedBroadcastChannel { postMessage() {} close() {} }
    vi.stubGlobal('BroadcastChannel', IsolatedBroadcastChannel)
    examsAPI.saveAnswers.mockImplementation((_examId, items) => Promise.resolve({
      data: { server_now: SERVER_NOW, results: items.map(item => ({ question_id: item.question_id, ok: true, version: 1 })) },
    }))
  })
  afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals() })

  function mountExpired() {
    examsAPI.getSession.mockImplementation(() => Promise.resolve({
      data: sessionFor('started', { submission: { expires_at: SERVER_NOW } }),
    }))
    return mount(ExamView, { global: { stubs: { AppLayout: { template: '<div><slot /></div>' }, teleport: true } } })
  }

  async function settle() {
    for (let i = 0; i < 6; i += 1) await flushPromises()
  }

  it('到时自动交卷失败后按 1s/2s/4s 最多重试三次', async () => {
    vi.useFakeTimers()
    examsAPI.submit.mockRejectedValue(new Error('network down'))
    const wrapper = mountExpired()
    await settle()
    expect(examsAPI.submit).toHaveBeenCalledTimes(1)

    await vi.advanceTimersByTimeAsync(999)
    await settle()
    expect(examsAPI.submit).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1)
    await settle()
    expect(examsAPI.submit).toHaveBeenCalledTimes(2)

    await vi.advanceTimersByTimeAsync(2000)
    await settle()
    expect(examsAPI.submit).toHaveBeenCalledTimes(3)

    await vi.advanceTimersByTimeAsync(4000)
    await settle()
    expect(examsAPI.submit).toHaveBeenCalledTimes(4)

    // 重试预算耗尽：继续推进时间也不再提交
    await vi.advanceTimersByTimeAsync(60_000)
    await settle()
    expect(examsAPI.submit).toHaveBeenCalledTimes(4)
    wrapper.unmount()
  })

  it('自动重试成功即取消剩余重试', async () => {
    vi.useFakeTimers()
    examsAPI.submit
      .mockRejectedValueOnce(new Error('network down'))
      .mockResolvedValue({ data: sessionFor('submitted') })
    const wrapper = mountExpired()
    await settle()
    expect(examsAPI.submit).toHaveBeenCalledTimes(1)

    await vi.advanceTimersByTimeAsync(1000)
    await settle()
    expect(examsAPI.submit).toHaveBeenCalledTimes(2)

    await vi.advanceTimersByTimeAsync(60_000)
    await settle()
    expect(examsAPI.submit).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('已交卷')
    wrapper.unmount()
  })

  it('离线时不安排自动重试', async () => {
    vi.useFakeTimers()
    vi.stubGlobal('navigator', { onLine: false })
    examsAPI.submit.mockRejectedValue(new Error('network down'))
    const wrapper = mountExpired()
    await settle()
    expect(examsAPI.submit).toHaveBeenCalledTimes(1)

    await vi.advanceTimersByTimeAsync(60_000)
    await settle()
    expect(examsAPI.submit).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })
})

describe('ExamView 离线草稿与服务器逐题合并', () => {
  const key = 'exam-answer-queue:3:7'
  const server = [
    { question_id: 1, selected_options: ['B'], version: 6 },
    { question_id: 3, code_answer: 'new server code', version: 3 },
  ]
  function cache(data) {
    localStorage.setItem(key, JSON.stringify({ submissionId: 7, ...data }))
  }
  let wrapper
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.useFakeTimers()
    vi.resetAllMocks()
    localStorage.clear()
    examsAPI.saveAnswers.mockImplementation((_id, items) => Promise.resolve({ data: {
      server_now: SERVER_NOW,
      results: items.map(item => ({ question_id: item.question_id, ok: true, version: item.expected_version + 1 })),
    } }))
  })
  afterEach(() => { wrapper?.unmount(); vi.useRealTimers() })

  it('仅存待确认题目和编辑基线，事件队列不能让未编辑题回滚', async () => {
    wrapper = await mountExam('started', { saved_answers: server })
    wrapper.vm.stageAnswer(1, ['A'])
    wrapper.vm.stageAnswer(2, { blank1: '草稿' })
    const saved = JSON.parse(localStorage.getItem(key))
    expect(saved.baseVersions).toEqual({ 1: 6, 2: 0 })
    expect(saved.pending).toEqual({ 1: ['A'], 2: { blank1: '草稿' } })
    expect(saved.answers).toBeUndefined()
    wrapper.unmount()
    cache({ pending: {}, answers: { 1: ['A'], 3: 'old server code' }, events: [{ kind: 'blur', client_ts: SERVER_NOW }] })
    wrapper = await mountExam('started', { saved_answers: server })
    expect(wrapper.vm.answers[1]).toEqual(['B'])
    expect(wrapper.vm.answers[3]).toBe('new server code')
    await vi.advanceTimersByTimeAsync(110)
    expect(examsAPI.saveAnswers.mock.calls[0][1]).toEqual([])
    expect(examsAPI.saveAnswers.mock.calls[0][3][0].kind).toBe('blur')
  })

  it.each([{ 1: 5, 2: 0 }, { 2: 0 }])('旧版或基线落后：只自动同步无冲突题，点击遮罩或再次刷新不等于选用服务器 %o', async baseVersions => {
    cache({ answers: { 1: ['A'], 3: 'old' }, pending: { 1: ['A'], 2: { blank1: '草稿' } }, baseVersions })
    wrapper = await mountExam('started', { saved_answers: server })
    await vi.advanceTimersByTimeAsync(220)
    expect(examsAPI.saveAnswers.mock.calls[0][1]).toEqual([{ question_id: 2, expected_version: 0, text_answers: { blank1: '草稿' } }])
    expect(wrapper.vm.answers[3]).toBe('new server code')
    expect(wrapper.get('[data-testid="conflict-server"]').text()).toBe('B')
    expect(wrapper.get('[data-testid="conflict-local"]').text()).toBe('A')
    await wrapper.get('.conflict-backdrop').trigger('click')
    expect(wrapper.vm.pending[1]).toEqual(['A'])
    wrapper.unmount()
    wrapper = await mountExam('started', { saved_answers: server })
    await vi.advanceTimersByTimeAsync(110)
    expect(examsAPI.saveAnswers).toHaveBeenCalledTimes(1)
    await wrapper.get('[data-testid="conflict-use-local"]').trigger('click')
    await flushPromises()
    expect(examsAPI.saveAnswers.mock.calls[1][1]).toEqual([{ question_id: 1, expected_version: 6, selected_options: ['A'] }])
    expect(wrapper.vm.versions[1]).toBe(7)
    expect(localStorage.getItem(key)).toBeNull()
  })

  it('旧缓存无版本且服务端从未作答，也须明确确认；选服务端应恢复默认内容并显示已保存', async () => {
    cache({ pending: { 3: '不可自动提交' }, answers: { 3: '不可自动提交' } })
    wrapper = await mountExam('started')
    await vi.advanceTimersByTimeAsync(110)
    expect(examsAPI.saveAnswers).not.toHaveBeenCalled()
    await wrapper.get('[data-testid="conflict-use-server"]').trigger('click')
    await flushPromises()
    expect(wrapper.vm.answers[3]).toBe(QUESTIONS[2].starter_code)
    expect(wrapper.vm.saveState).toBe('saved')
    expect(localStorage.getItem(key)).toBeNull()
  })

  it('版本一致允许自动续传，未保存题不从旧整卷快照获取', async () => {
    cache({ pending: { 1: ['A'] }, baseVersions: { 1: 6 } })
    wrapper = await mountExam('started', { saved_answers: server })
    expect(wrapper.vm.answers[1]).toEqual(['A'])
    await vi.advanceTimersByTimeAsync(110)
    expect(examsAPI.saveAnswers.mock.calls[0][1][0].expected_version).toBe(6)
    expect(localStorage.getItem(key)).toBeNull()
  })

  it('换机尚未接管时保留本地未同步稿，不遮挡接管、不盖过服务器当前答案', async () => {
    cache({ pending: { 1: ['A'] }, answers: { 1: ['A'] } })
    wrapper = await mountExam('started', { saved_answers: server, access: { can_write: false, takeover_required: true } })
    window.dispatchEvent(new Event('blur'))
    await vi.advanceTimersByTimeAsync(12000)
    expect(wrapper.vm.answers[1]).toEqual(['B'])
    expect(wrapper.vm.conflict).toBeNull()
    expect(examsAPI.saveAnswers).not.toHaveBeenCalled()
    expect(JSON.parse(localStorage.getItem(key)).pending[1]).toEqual(['A'])
  })

  it('冲突读取失败禁止误用空答案；重试成功后选择服务器版不发写入', async () => {
    wrapper = await mountExam('started')
    examsAPI.getSession.mockRejectedValueOnce(new Error('offline')).mockResolvedValue({ data: sessionFor('started', { saved_answers: server }) })
    examsAPI.saveAnswers.mockResolvedValueOnce({ data: { server_now: SERVER_NOW, results: [
      { question_id: 1, ok: false, code: 'ANSWER_VERSION_CONFLICT' },
    ] } })
    wrapper.vm.stageAnswer(1, ['A'])
    await wrapper.vm.flushPending()
    await flushPromises()
    expect(wrapper.get('[data-testid="conflict-local"]').text()).toBe('A')
    expect(wrapper.find('[data-testid="conflict-use-server"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="conflict-use-local"]').exists()).toBe(false)
    expect(localStorage.getItem(key)).toContain('"A"')
    await wrapper.get('[data-testid="conflict-retry"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="conflict-server"]').text()).toBe('B')
    await wrapper.get('[data-testid="conflict-use-server"]').trigger('click')
    await flushPromises()
    expect(wrapper.vm.answers[1]).toEqual(['B'])
    expect(wrapper.vm.saveState).toBe('saved')
    expect(examsAPI.saveAnswers).toHaveBeenCalledTimes(1)
  })
})

describe('ExamView Wave 2 契约回归（S26–S35 / S53 / S55 / S58 / S61）', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    localStorage.clear()
    sessionStorage.clear()
    class IsolatedBroadcastChannel { postMessage() {} close() {} }
    vi.stubGlobal('BroadcastChannel', IsolatedBroadcastChannel)
    examsAPI.saveAnswers.mockImplementation((_examId, items) => Promise.resolve({
      data: { server_now: SERVER_NOW, results: items.map(item => ({ question_id: item.question_id, ok: true, version: 1 })) },
    }))
    examsAPI.sampleRun.mockResolvedValue({ data: { status: 'accepted', output: 'ok', execution_time_ms: 8 } })
  })
  afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); document.body.style.overflow = '' })

  it('S26/S55: 考前说明页不拉取试题也不启动计时；开考失败且核实失败时禁止盲目重发', async () => {
    const wrapper = await mountExam(null, {
      exam: { student_status: 'ready', start_at: '2026-08-12T03:00:00Z', end_at: '2026-08-12T05:00:00Z' },
      access: { submission: null },
    })
    expect(examsAPI.start).not.toHaveBeenCalled()
    expect(examsAPI.getQuestions).not.toHaveBeenCalled()
    expect(wrapper.find('.timer').exists()).toBe(false)
    expect(wrapper.find('.workspace').exists()).toBe(false)
    expect(wrapper.text()).toContain('进入此页尚未开始计时')
    expect(wrapper.text()).toContain('不自动认定作弊，也不自动扣分')

    await wrapper.get('.start-button').trigger('click')
    expect(wrapper.get('[role="dialog"]').text()).toContain('确认开始考试？')

    examsAPI.start.mockRejectedValueOnce(new Error('timeout'))
    examsAPI.getSession.mockRejectedValueOnce(new Error('offline'))
    const startConfirm = wrapper.findAll('[role="dialog"] button').find(b => b.text().includes('开始计时'))
    await startConfirm.trigger('click')
    await flushPromises()

    expect(examsAPI.getSession).toHaveBeenCalledTimes(2)
    expect(wrapper.get('.start-button').element.disabled).toBe(true)
    expect(wrapper.find('[data-testid="check-start-status"]').exists()).toBe(true)

    // 核实服务器发现已创建答卷：直接进入作答，不重复调用 start
    examsAPI.getSession.mockResolvedValueOnce({ data: sessionFor('started') })
    await wrapper.get('[data-testid="check-start-status"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('.workspace').exists()).toBe(true)
    expect(examsAPI.start).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('S27: 倒计时不使用 aria-live 逐秒播报；支持清除本题选择与安全代码块渲染', async () => {
    vi.useFakeTimers()
    const wrapper = await mountExam('started', {
      questions: [
        {
          id: 1,
          question_type: 'single_choice',
          prompt: '输出是什么？\n```python\nprint(1 + 2)\n```',
          options: { A: '2', B: '3' },
          points: 5,
        },
      ],
    })
    const timer = wrapper.get('.timer')
    expect(timer.attributes('aria-live')).toBeUndefined()
    expect(timer.attributes('role')).toBeUndefined()
    expect(wrapper.find('.code-block').exists()).toBe(true)
    expect(wrapper.find('.code-block .cb-copy').exists()).toBe(true)

    await wrapper.get('input[name="q-1"]').setValue()
    expect(wrapper.vm.answers[1]).toEqual(['A'])
    await wrapper.get('.ex-clear-choice').trigger('click')
    expect(wrapper.vm.answers[1]).toEqual([])
    wrapper.unmount()
  })

  it('S28: 交卷弹窗支持点击未答题号跳转；保存失败阻止主动交卷', async () => {
    const wrapper = await mountExam('started')
    await wrapper.get('.submit-button').trigger('click')
    const jump = wrapper.get('[data-testid="jump-unanswered-2"]')
    await jump.trigger('click')
    await flushPromises()
    expect(wrapper.vm.currentQuestion).toBe(2)
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)

    // 修改答案并模拟保存失败：主动交卷必须被阻止且不调用 submit
    wrapper.vm.stageAnswer(1, ['A'])
    examsAPI.saveAnswers.mockRejectedValueOnce(new Error('save failed'))
    await wrapper.get('.submit-button').trigger('click')
    await wrapper.get('[data-testid="confirm-submit-exam"]').trigger('click')
    await flushPromises()
    expect(examsAPI.submit).not.toHaveBeenCalled()
    expect(wrapper.find('.result-panel').exists()).toBe(false)
    wrapper.unmount()
  })

  it('S29: 编程题展示公开样例表，保存答案不触发自测，且不渲染私测/参考解', async () => {
    const wrapper = await mountExam('started', {
      questions: [{
        ...QUESTIONS[2],
        reference_solution: 'SECRET_REFERENCE_SOLUTION',
        hidden_tests: [{ input: 'secret_case', expected: 999 }],
      }],
    })
    expect(wrapper.text()).toContain('输入与输出')
    expect(wrapper.text()).toContain('1, 2')
    expect(wrapper.text()).not.toContain('SECRET_REFERENCE_SOLUTION')
    expect(wrapper.text()).not.toContain('secret_case')

    await wrapper.get('textarea.code-editor').setValue('def add(a, b):\n    return a + b')
    await wrapper.get('[data-action="save-code-3"]').trigger('click')
    await flushPromises()
    expect(examsAPI.saveAnswers).toHaveBeenCalledTimes(1)
    expect(examsAPI.sampleRun).not.toHaveBeenCalled()

    // sampleRun 返回 DEVICE_SUPERSEDED 时立即切换只读
    examsAPI.sampleRun.mockRejectedValueOnce({
      response: { status: 409, data: { detail: { code: 'DEVICE_SUPERSEDED' } } },
    })
    await wrapper.get('[data-action="run-code-3"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('本设备已切换为只读')
    expect(wrapper.find('textarea.code-editor').exists()).toBe(false)
    wrapper.unmount()
  })

  it('S30: 离线且本机存储写入失败时，不得声称“仅本地暂存”或“已暂存在本机”', async () => {
    vi.stubGlobal('navigator', { onLine: false })
    const wrapper = await mountExam('started')
    const spy = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('QuotaExceededError', 'QuotaExceededError')
    })
    try {
      wrapper.vm.stageAnswer(1, ['A'])
      await wrapper.vm.$nextTick()
      expect(wrapper.text()).toContain('本机无法备份')
      expect(wrapper.text()).not.toContain('仅本地暂存')
      expect(wrapper.text()).not.toContain('已暂存在本机')
    } finally {
      spy.mockRestore()
      wrapper.unmount()
    }
  })

  it('S31: 换机密码不写入 localStorage/sessionStorage，取消与卸载立即清空', async () => {
    const wrapper = await mountExam('started', { access: { can_write: false, takeover_required: true } })
    await wrapper.get('.integrity-banner button').trigger('click')
    await wrapper.get('[data-testid="takeover-password"]').setValue('TopSecret#123')
    expect(JSON.stringify(localStorage)).not.toContain('TopSecret#123')
    expect(JSON.stringify(sessionStorage)).not.toContain('TopSecret#123')
    expect(wrapper.vm.dialog.password).toBeUndefined()

    await wrapper.get('.confirm-actions .btn-ghost').trigger('click')
    expect(wrapper.vm.takeoverPassword).toBe('')
    wrapper.unmount()
  })

  it('S34: 讲评页严格按可见性开关控制 DOM，未授权字段不得渲染（含 CSS 隐藏）', async () => {
    const wrapper = await mountExam('graded', {
      visibility: { score: false, questions: true, answers: false, rubric: false, commentary: false, review_released: true },
      submission: { score: 42, score_visible: true },
      questions: [{
        ...QUESTIONS[0],
        correct_answer: { correct: ['B'] },
        explanation: 'HIDDEN_COMMENTARY_TEXT',
        rubric_breakdown: [{ label: 'HIDDEN_RUBRIC_ITEM', score: 5, max_score: 10 }],
      }],
      saved_answers: [{ question_id: 1, score: 8, manual_score_reason: 'HIDDEN_MANUAL_REASON', selected_options: ['A'] }],
    })
    const html = wrapper.html()
    expect(html).not.toContain('42 / 60')
    expect(html).not.toContain('正确答案')
    expect(html).not.toContain('HIDDEN_COMMENTARY_TEXT')
    expect(html).not.toContain('HIDDEN_RUBRIC_ITEM')
    expect(html).not.toContain('HIDDEN_MANUAL_REASON')
    wrapper.unmount()
  })

  it.each([
    ['manual', '交卷成功'],
    ['time_expired', '考试时间已到，系统已自动交卷'],
    ['teacher_forced', '教师已收卷'],
  ])('交卷提示以服务器回执 %s 为准', async (reason, message) => {
    const wrapper = await mountExam('started')
    examsAPI.submit.mockResolvedValueOnce({ data: sessionFor('graded', { submission: { submission_reason: reason } }) })
    await wrapper.vm.submitExam({ confirmed: true })
    await flushPromises()
    expect(showToast).toHaveBeenLastCalledWith(message, 'success')
    wrapper.unmount()
  })

  it('S35: 交卷回执丢失时锁定页面，点击“重新查询交卷状态”先查服务器而不重发 submit', async () => {
    const wrapper = await mountExam('started')
    examsAPI.submit.mockRejectedValueOnce(new Error('timeout'))
    examsAPI.getSession.mockRejectedValueOnce(new Error('timeout'))

    await wrapper.vm.submitExam({ confirmed: true })
    await flushPromises()
    expect(wrapper.text()).toContain('未收到交卷回执')
    expect(wrapper.find('input[type="radio"]').exists()).toBe(false)

    examsAPI.getSession.mockResolvedValueOnce({ data: sessionFor('submitted') })
    await wrapper.get('[data-testid="verify-receipt"]').trigger('click')
    await flushPromises()
    expect(examsAPI.submit).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('服务器已收到本次答卷')
    wrapper.unmount()
  })

  it('S35b: 同浏览器副标签页展示独立只读页并停止自动保存与监考事件', async () => {
    vi.useFakeTimers()
    const channels = []
    class SharedChannel {
      constructor() { channels.push(this) }
      postMessage() {}
      close() {}
    }
    vi.stubGlobal('BroadcastChannel', SharedChannel)
    const wrapper = await mountExam('started')
    channels[0].onmessage({ data: { type: 'active', target: wrapper.vm.tabId, sender: 'primary-tab' } })
    await wrapper.vm.$nextTick()

    expect(wrapper.text()).toContain('此页面已切换为只读')
    expect(wrapper.text()).toContain('同浏览器多标签页打开')
    expect(wrapper.find('input[type="radio"]').exists()).toBe(false)
    wrapper.vm.stageAnswer(1, ['A'])
    window.dispatchEvent(new Event('blur'))
    window.dispatchEvent(new Event('focus'))
    await vi.advanceTimersByTimeAsync(12_000)
    await flushPromises()
    expect(examsAPI.saveAnswers).not.toHaveBeenCalled()
    expect(examsAPI.submit).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('S32: 冲突选择采用服务器答案且无待写草稿时，再次向服务器核对写入资格', async () => {
    const wrapper = await mountExam('started', {
      saved_answers: [{ question_id: 1, version: 3, selected_options: ['B'] }],
    })
    await wrapper.vm.openConflict(1)
    await flushPromises()
    const callsBefore = examsAPI.getSession.mock.calls.length
    wrapper.vm.resolveConflict('server')
    await flushPromises()
    expect(examsAPI.getSession.mock.calls.length).toBeGreaterThan(callsBefore)
    wrapper.unmount()
  })

  it('S58: 窄屏模式展示单份提交入口与答题卡抽屉，并列出未答题号', async () => {
    vi.stubGlobal('matchMedia', () => ({
      matches: true,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    }))
    const wrapper = await mountExam('started')
    expect(wrapper.find('.ex-mobile-bar').exists()).toBe(true)
    expect(wrapper.find('.ex-mobile-foot').exists()).toBe(true)
    await wrapper.get('.ex-mobile-sheet-btn').trigger('click')
    expect(wrapper.get('[role="dialog"]').text()).toContain('未答题号')
    expect(wrapper.get('[role="dialog"]').text()).toContain('第 2 题')
    wrapper.unmount()
  })

  it('窄屏跳题等待抽屉关闭并按吸顶栏实际高度设置滚动留白', async () => {
    vi.stubGlobal('matchMedia', () => ({
      matches: true,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    }))
    const host = document.createElement('div')
    document.body.appendChild(host)
    examsAPI.getSession.mockResolvedValue({ data: sessionFor('started') })
    const wrapper = mount(ExamView, {
      attachTo: host,
      global: { stubs: { AppLayout: { template: '<div><slot /></div>' }, teleport: true } },
    })
    await flushPromises()
    const card = wrapper.get('#question-2').element
    const bar = wrapper.get('.ex-mobile-bar').element
    bar.getBoundingClientRect = () => ({ height: 74 })
    card.scrollIntoView = vi.fn()
    const originalRaf = window.requestAnimationFrame
    window.requestAnimationFrame = (callback) => { callback(0); return 1 }
    try {
      wrapper.vm.scrollToQuestion(2, { closeDrawer: true })
      await flushPromises()
      await wrapper.vm.$nextTick()
      expect(card.scrollIntoView).toHaveBeenCalledWith({ behavior: 'smooth', block: 'start' })
      expect(parseFloat(card.style.scrollMarginTop)).toBeGreaterThanOrEqual(132)
    } finally {
      window.requestAnimationFrame = originalRaf
      wrapper.unmount()
      host.remove()
    }
  })

  it('大量长代码答案分块顺序保存，全部完成前不向调用方报告成功', async () => {
    const questions = Array.from({ length: 9 }, (_, i) => ({
      id: i + 1, question_type: 'code', prompt: `Q${i}`, starter_code: '',
      public_cases: [], points: 1,
    }))
    examsAPI.getSession.mockResolvedValue({ data: sessionFor('started', { questions }) })
    const batches = []
    examsAPI.saveAnswers.mockImplementation((_examId, items) => {
      batches.push(items)
      return Promise.resolve({
        data: { server_now: SERVER_NOW, results: items.map(item => ({
          question_id: item.question_id, ok: true, version: 1,
        })) },
      })
    })
    const wrapper = mount(ExamView, {
      global: { stubs: { AppLayout: { template: '<div><slot /></div>' }, teleport: true } },
    })
    await flushPromises()
    for (let id = 1; id <= 9; id += 1) wrapper.vm.stageAnswer(id, 'a'.repeat(60000) + id)
    const result = await wrapper.vm.flushPending()
    await flushPromises()
    expect(result.ok).toBe(true)
    expect(batches.length).toBeGreaterThan(1)
    expect(batches.reduce((total, items) => total + items.length, 0)).toBe(9)
    expect(Object.keys(wrapper.vm.pending)).toHaveLength(0)
    wrapper.unmount()
  })
})
