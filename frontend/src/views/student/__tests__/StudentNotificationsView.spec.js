// 学生通知中心（批次 2）：加载、空态、未读标记与跳转
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { DOMWrapper, mount, flushPromises } from '@vue/test-utils'
import { createRouter, createWebHistory } from 'vue-router'
import { createPinia } from 'pinia'

const api = vi.hoisted(() => ({
  list: vi.fn(),
  markRead: vi.fn(),
  markAllRead: vi.fn(),
}))

const appeals = vi.hoisted(() => ({ mine: vi.fn(), reply: vi.fn(), withdraw: vi.fn(), create: vi.fn() }))

vi.mock('../../../api/notifications.js', () => ({ notificationsAPI: api }))
vi.mock('../../../api/appeals.js', () => ({ appealsAPI: appeals }))

import StudentNotificationsView from '../StudentNotificationsView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', component: { template: '<div />' } },
    { path: '/student/notifications', component: StudentNotificationsView },
    { path: '/student/submissions/:id', component: { template: '<div class="submission" />' } },
  ],
})

async function mountView(path = '/student/notifications', { realDrawer = false } = {}) {
  await router.push(path)
  await router.isReady()
  return mount(StudentNotificationsView, {
    ...(realDrawer ? { attachTo: document.body } : {}),
    global: {
      plugins: [router, createPinia()],
      stubs: {
        Teleport: !realDrawer,
        AppLayout: { template: '<div class="layout-stub"><slot /></div>' },
        AppIcon: { template: '<span class="icon-stub" />', props: ['name', 'size'] },
        DsSelect: { template: '<select><slot /></select>', props: ['modelValue'] },
      },
    },
  })
}

describe('StudentNotificationsView', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    appeals.mine.mockResolvedValue({ data: { items: [] } })
  })

  it('渲染派生通知并显示未读数', async () => {
    api.list.mockResolvedValue({
      data: {
        items: [
          { id: 1, type: 'grading', title: 'AI 评分已完成', content: '你的作业提交已评分：80 分', route: '/student/submissions/3', is_read: false, created_at: '2026-10-13T01:00:00Z' },
        ],
        unread_count: 1,
        total: 1,
      },
    })
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('AI 评分已完成')
    expect(wrapper.text()).toContain('1 条未读')
    expect(api.list).toHaveBeenCalledWith({})
  })

  it('空态提示不隐藏未读筛选说明', async () => {
    api.list.mockResolvedValue({ data: { items: [], unread_count: 0, total: 0 } })
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('暂无通知')
  })

  it('点击查看详情会先标记已读再跳转', async () => {
    api.list.mockResolvedValue({
      data: {
        items: [{ id: 7, type: 'appeal', title: '成绩异议已改分', content: '原分 60 → 82', route: '/student/submissions/3', is_read: false, created_at: '2026-10-13T01:00:00Z' }],
        unread_count: 1,
        total: 1,
      },
    })
    api.markRead.mockResolvedValue({ status: 204 })
    const wrapper = await mountView()
    await flushPromises()
    await wrapper.find('.text-btn').trigger('click')
    await flushPromises()
    expect(api.markRead).toHaveBeenCalledWith(7)
    expect(router.currentRoute.value.path).toBe('/student/submissions/3')
  })

  it('仅未读页面标记无跳转通知：重复点击只写一次，回执成功后从列表移除', async () => {
    const row = { id: 17, title: '改分通知', is_read: false }
    api.list.mockResolvedValue({ data: { items: [row, { ...row, id: 18, title: '另一条通知' }], unread_count: 2 } })
    let finish
    api.markRead.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const wrapper = await mountView()
    await flushPromises()
    await wrapper.findAll('.seg-btn')[1].trigger('click')
    await flushPromises()
    const button = wrapper.get('.notice-link')
    await button.trigger('click')
    await button.trigger('click')
    finish({ status: 204 })
    await flushPromises()
    expect(api.markRead).toHaveBeenCalledTimes(1)
    expect(wrapper.get('.unread-summary').text()).toContain('1 条未读')
    expect(wrapper.findAll('.notice-card')).toHaveLength(1)
    expect(wrapper.get('.notice-title').text()).toBe('另一条通知')
    expect(wrapper.get('.primary-tabs .count').text()).toBe('1')
    wrapper.unmount()
  })

  it('快速返回全部通知时忽略较早的未读查询', async () => {
    const row = { id: 21, title: '已读保留', is_read: true }
    let finish
    api.list.mockResolvedValue({ data: { items: [row], unread_count: 0 } })
      .mockResolvedValueOnce({ data: { items: [row], unread_count: 0 } })
      .mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const wrapper = await mountView()
    await flushPromises()
    const [all, unread] = wrapper.findAll('.seg-btn')
    await unread.trigger('click')
    await all.trigger('click')
    await flushPromises()
    finish({ data: { items: [], unread_count: 0 } })
    await flushPromises()
    expect(all.attributes('aria-pressed')).toBe('true')
    expect(wrapper.get('.notice-title').text()).toBe('已读保留')
    wrapper.unmount()
  })

  it('未读项超出返回上限时，已读后取回下一条', async () => {
    const first = { id: 21, title: '第一条', is_read: false }
    const next = { id: 22, title: '第二条', is_read: false }
    api.list.mockResolvedValueOnce({ data: { items: [first], unread_count: 2 } })
      .mockResolvedValueOnce({ data: { items: [first], unread_count: 2 } })
      .mockResolvedValueOnce({ data: { items: [next], unread_count: 1 } })
    api.markRead.mockResolvedValue({ status: 204 })
    const wrapper = await mountView()
    await flushPromises()
    await wrapper.findAll('.seg-btn')[1].trigger('click')
    await flushPromises()
    await wrapper.get('.notice-link').trigger('click')
    await flushPromises()
    expect(api.list).toHaveBeenCalledTimes(3)
    expect(api.list).toHaveBeenLastCalledWith({ unread_only: true })
    expect(wrapper.get('.notice-title').text()).toBe('第二条')
    wrapper.unmount()
  })

  it('写入已读失败不扣减，允许重试', async () => {
    api.list.mockResolvedValue({ data: { items: [{ id: 5, title: '课时改分', is_read: false }], unread_count: 1 } })
    api.markRead.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({ status: 204 })
    const wrapper = await mountView()
    await flushPromises()
    await wrapper.get('.notice-link').trigger('click')
    await flushPromises()
    expect(wrapper.get('.unread-summary').text()).toContain('1 条未读')
    await wrapper.get('.notice-link').trigger('click')
    await flushPromises()
    expect(wrapper.get('.unread-summary').text()).toContain('0 条未读')
    wrapper.unmount()
  })

  it('我的成绩异议页签展示进度并支持补充说明', async () => {
    api.list.mockResolvedValue({ data: { items: [], unread_count: 0, total: 0 } })
    appeals.mine.mockResolvedValue({
      data: {
        items: [{
          id: 5, target_kind: 'submission', target_id: 3, status: 'pending',
          reason: '老师您好，这道题的第三组测试我认为我的解法是正确的，请求复核。',
          student_reply: null, handler_comment: null, score_before: 60, score_after: null,
          title: '正数求和', can_withdraw: true,
        }],
      },
    })
    appeals.reply.mockResolvedValue({ data: { ok: true, status: 'pending' } })
    const wrapper = await mountView()
    await flushPromises()
    await wrapper.findAll('.tab')[1].trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('待处理')
    expect(wrapper.text()).toContain('正数求和')

    await wrapper.find('.notice-foot .text-btn').trigger('click')
    await wrapper.find('.handle-card textarea').setValue('补充：我使用了迭代写法')
    await wrapper.find('.handle-actions .btn-primary').trigger('click')
    await flushPromises()
    expect(appeals.reply).toHaveBeenCalledWith(5, '补充：我使用了迭代写法')
  })

  it('加载失败显示重试入口', async () => {
    api.list.mockRejectedValue(new Error('boom'))
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('加载失败')
    wrapper.unmount()
  })

  it('标记已读失败时回滚顶栏未读事件且不跳转详情，成功时同步新未读数', async () => {
    const events = []
    const onUnread = e => events.push(e.detail.count)
    window.addEventListener('student:notifications-unread', onUnread)
    try {
      api.list.mockResolvedValue({
        data: {
          items: [{ id: 9, type: 'grading', title: '评分完成', route: '/student/submissions/9', is_read: false }],
          unread_count: 2,
        },
      })
      api.markRead.mockRejectedValueOnce(new Error('network')).mockResolvedValueOnce({ status: 204 })
      const wrapper = await mountView()
      await flushPromises()
      expect(events.at(-1)).toBe(2)

      await wrapper.get('.notice-link').trigger('click')
      await flushPromises()
      expect(router.currentRoute.value.path).toBe('/student/notifications')
      expect(wrapper.get('.unread-summary').text()).toContain('2 条未读')
      expect(events.at(-1)).toBe(2)

      await wrapper.get('.notice-link').trigger('click')
      await flushPromises()
      expect(events.at(-1)).toBe(1)
      expect(router.currentRoute.value.path).toBe('/student/submissions/9')
      wrapper.unmount()
    } finally {
      window.removeEventListener('student:notifications-unread', onUnread)
    }
  })

  it('按 expires_at 过滤已过期公告', async () => {
    api.list.mockResolvedValue({
      data: {
        items: [
          { id: 1, type: 'announcement', title: '过期公告', expires_at: '2020-01-01T00:00:00Z', is_read: false },
          { id: 2, type: 'announcement', title: '有效公告', expires_at: '2099-01-01T00:00:00Z', is_read: false },
        ],
        unread_count: 1,
      },
    })
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.text()).not.toContain('过期公告')
    expect(wrapper.text()).toContain('有效公告')
    wrapper.unmount()
  })

  it('从作业提交查看进度仅显示该类型和编号的异议，并可返回全部', async () => {
    api.list.mockResolvedValue({ data: { items: [], unread_count: 0 } })
    appeals.mine.mockResolvedValue({ data: { items: [
      { id: 91, target_kind: 'practice_submission', target_id: 10, title: '同编号的练习', status: 'pending' },
      { id: 92, target_kind: 'submission', target_id: 11, title: '另一份作业', status: 'pending' },
      { id: 93, target_kind: 'submission', target_id: 10, title: '所选作业', status: 'adjusted' },
    ] } })
    const wrapper = await mountView('/student/notifications?tab=appeals&target_kind=submission&target_id=10')
    try {
      await flushPromises()
      const titles = () => wrapper.findAll('.appeal-title').map(node => node.text())
      expect(titles()).toEqual(['所选作业'])
      await router.push('/student/notifications?tab=appeals&target_kind=submission&target_id=20')
      await flushPromises()
      expect(titles()).toEqual([])
      expect(wrapper.text()).toContain('本次提交暂无异议记录')
      const all = wrapper.findAll('button').find(node => node.text() === '查看全部异议')
      await all.trigger('click')
      await flushPromises()
      expect(router.currentRoute.value.query).toEqual({ tab: 'appeals' })
      expect(titles()).toEqual(['同编号的练习', '另一份作业', '所选作业'])
    } finally {
      wrapper.unmount()
    }
  })

  it('从旧记录改选另一份提交后，成功页和刷新链接都指向新申请', async () => {
    api.list.mockResolvedValue({ data: { items: [], unread_count: 0 } })
    appeals.mine.mockImplementation(params => Promise.resolve({ data: { items: [{
      id: 1, target_kind: 'submission', target_id: Number(params?.target_id),
      title: `作业 #${params?.target_id}`, status: 'pending',
    }] } }))
    appeals.create.mockResolvedValue({ data: { id: 2, target_kind: 'submission', target_id: 88 } })
    const wrapper = await mountView('/student/notifications?tab=appeals&target_kind=submission&target_id=77&apply=1')
    try {
      await flushPromises()
      await wrapper.get('#manual-appeal-id').setValue('88')
      await wrapper.get('#manual-appeal-reason').setValue('a'.repeat(20))
      await wrapper.get('#manual-appeal-form').trigger('submit')
      await flushPromises()
      expect(appeals.create).toHaveBeenCalledWith({ target_kind: 'submission', target_id: 88, reason: 'a'.repeat(20) })
      expect(router.currentRoute.value.query).toEqual({ tab: 'appeals', target_kind: 'submission', target_id: '88' })
      expect(wrapper.get('.appeal-title').text()).toBe('作业 #88')
      expect(wrapper.find('#manual-appeal-form').exists()).toBe(false)
    } finally { wrapper.unmount() }
  })

  it('进度链接按目标查历史；快速切换或返回全部不复用上次的结果', async () => {
    const item = (id, title) => ({ id, target_kind: 'submission', target_id: id, title, status: 'pending' })
    api.list.mockResolvedValue({ data: { items: [], unread_count: 0 } })
    let release
    appeals.mine.mockImplementation(params => {
      if (params?.target_id === '40') return new Promise(resolve => { release = resolve })
      const row = params?.target_id === '41' ? item(41, '较早的指定记录') : item(77, '近期的一般记录')
      return Promise.resolve({ data: { items: [row] } })
    })
    const wrapper = await mountView('/student/notifications?tab=appeals&target_kind=submission&target_id=40')
    try {
      await flushPromises()
      expect(appeals.mine).toHaveBeenCalledWith({ target_kind: 'submission', target_id: '40' })
      await router.push('/student/notifications?tab=appeals&target_kind=submission&target_id=41')
      await flushPromises()
      expect(wrapper.get('.appeal-title').text()).toBe('较早的指定记录')
      release({ data: { items: [item(40, '返回较晚的旧请求')] } })
      await flushPromises()
      expect(wrapper.get('.appeal-title').text()).toBe('较早的指定记录')
      await wrapper.findAll('button').find(node => node.text() === '查看全部异议').trigger('click')
      await flushPromises()
      expect(wrapper.get('.appeal-title').text()).toBe('近期的一般记录')
    } finally {
      wrapper.unmount()
    }
  })

  it('支持 ?tab=appeals、按后端能力隐藏操作，并校验 19/20/2001 字且不含课程总评', async () => {
    api.list.mockResolvedValue({ data: { items: [], unread_count: 0 } })
    appeals.mine.mockResolvedValue({
      data: {
        items: [
          { id: 1, target_kind: 'submission', target_id: 10, status: 'pending', reason: 'r', title: 'A', can_withdraw: false, can_reply: false },
          { id: 2, target_kind: 'submission', target_id: 11, status: 'regrading', reason: 'r', title: 'B', can_withdraw: true },
          { id: 3, target_kind: 'submission', target_id: 12, status: 'adjusted', reason: 'r', title: 'C', can_withdraw: false },
          { id: 4, target_kind: 'submission', target_id: 13, status: 'upheld', reason: 'r', title: 'D', can_withdraw: false },
          { id: 5, target_kind: 'submission', target_id: 14, status: 'rejected', reason: 'r', title: 'E', can_withdraw: false },
          { id: 6, target_kind: 'submission', target_id: 15, status: 'withdrawn', reason: 'r', title: 'F', can_withdraw: false },
        ],
      },
    })
    appeals.create.mockResolvedValue({ data: { id: 99 } })
    const wrapper = await mountView('/student/notifications?tab=appeals')
    await flushPromises()
    for (const label of ['待处理', '重评中', '已调整', '维持原分', '已驳回', '已撤回']) {
      expect(wrapper.text()).toContain(label)
    }
    const cards = wrapper.findAll('.appeal-card')
    expect(cards[0].find('.notice-foot').exists()).toBe(false)
    expect(cards[1].find('.notice-foot').exists()).toBe(true)

    await wrapper.findAll('button').find(b => b.text().includes('申请成绩异议')).trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('只有实际参与计分的 AI 评分结果可在公布后 7 天内申请。')
    expect(wrapper.get('#manual-appeal-form').text()).not.toContain('课程总评')
    await wrapper.get('#manual-appeal-id').setValue('88')
    await wrapper.get('#manual-appeal-reason').setValue('a'.repeat(19))
    await wrapper.get('#manual-appeal-form').trigger('submit')
    expect(appeals.create).not.toHaveBeenCalled()
    await wrapper.get('#manual-appeal-reason').setValue('a'.repeat(2001))
    await wrapper.get('#manual-appeal-form').trigger('submit')
    expect(appeals.create).not.toHaveBeenCalled()
    await wrapper.get('#manual-appeal-reason').setValue('a'.repeat(20))
    await wrapper.get('#manual-appeal-form').trigger('submit')
    await flushPromises()
    expect(appeals.create).toHaveBeenCalledWith({ target_kind: 'submission', target_id: 88, reason: 'a'.repeat(20) })
    wrapper.unmount()
  })

  it('S07：空提交将记录ID错误和红框精确指向记录ID输入框并聚焦，输入有效ID立即清除', async ({ onTestFinished }) => {
    api.list.mockResolvedValue({ data: { items: [], unread_count: 0 } })
    appeals.mine.mockResolvedValue({ data: { items: [] } })
    // 真实 Teleport 保持抽屉输入节点与 DOM 焦点，避免 stub 更新时替换输入节点。
    const view = await mountView('/student/notifications?tab=appeals', { realDrawer: true })
    onTestFinished(() => view.unmount())
    const wrapper = new DOMWrapper(document.body)
    await flushPromises()

    await wrapper.findAll('button').find((b) => b.text().includes('申请成绩异议')).trigger('click')
    await flushPromises()

    // 先填入合法理由，仅留空记录 ID -> 仅记录 ID 标红，理由文本框绝不误标红或显示 ID 错误
    await wrapper.get('#manual-appeal-reason').setValue('这是大于二十个字的有效异议说明，请教师核对边界用例。')
    const idField = wrapper.get('#manual-appeal-id').element
    const focusSpy = vi.spyOn(idField, 'focus')
    await wrapper.get('#manual-appeal-form').trigger('submit')
    await flushPromises()

    expect(wrapper.get('#manual-appeal-id').attributes('aria-invalid')).toBe('true')
    expect(wrapper.get('#manual-appeal-id').classes()).toContain('is-invalid')
    expect(wrapper.get('[data-testid="appeal-id-error"]').text()).toContain('请填写有效的正整数成绩记录 ID')
    expect(focusSpy).toHaveBeenCalled()
    expect(document.activeElement).toBe(idField)
    expect(wrapper.get('#manual-appeal-reason').attributes('aria-invalid')).toBeUndefined()
    expect(wrapper.find('[data-testid="appeal-reason-error"]').exists()).toBe(false)

    // 填入有效正整数 ID 后，记录 ID 错误与红框立即清除
    await wrapper.get('#manual-appeal-id').setValue('105')
    await flushPromises()
    expect(wrapper.get('#manual-appeal-id').attributes('aria-invalid')).toBeUndefined()
    expect(wrapper.find('[data-testid="appeal-id-error"]').exists()).toBe(false)

    // 清空整张表单提交 -> 两个字段各自显示自身错误，理由区不显示 ID 错误
    await wrapper.get('#manual-appeal-id').setValue('')
    await wrapper.get('#manual-appeal-reason').setValue('')
    await wrapper.get('#manual-appeal-form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('#manual-appeal-id').attributes('aria-invalid')).toBe('true')
    expect(wrapper.get('[data-testid="appeal-id-error"]').text()).toContain('请填写有效的正整数成绩记录 ID')
    expect(wrapper.get('[data-testid="appeal-reason-error"]').text()).toContain('异议说明')
    expect(wrapper.get('[data-testid="appeal-reason-error"]').text()).not.toContain('成绩记录 ID')
    for (const value of ['1.5', '1e3', '0', '-2', '9007199254740992']) {
      await wrapper.get('#manual-appeal-id').setValue(value)
      await wrapper.get('#manual-appeal-form').trigger('submit')
      await flushPromises()
      expect(wrapper.get('#manual-appeal-id').attributes('aria-invalid')).toBe('true')
    }
    expect(appeals.create).not.toHaveBeenCalled()
    const reasonFocus = vi.spyOn(wrapper.get('#manual-appeal-reason').element, 'focus')
    await wrapper.get('#manual-appeal-id').setValue('105')
    await wrapper.get('#manual-appeal-form').trigger('submit')
    await flushPromises()
    expect(reasonFocus).toHaveBeenCalled()
    expect(document.activeElement).toBe(wrapper.get('#manual-appeal-reason').element)
  })

  it('搜索默认列表外的记录：只请求最终关键词、忽略旧结果且清空后重取默认列表', async ({ onTestFinished }) => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    onTestFinished(() => vi.useRealTimers())
    api.list.mockResolvedValue({ data: { items: [], unread_count: 0 } })
    appeals.mine.mockResolvedValue({ data: { items: [] } })
    const row = (id, title) => ({ target_id: id, target_kind: 'submission', title, eligible: true })
    let finishSlow
    appeals.candidates = vi.fn(({ q }) => {
      if (q === '旧关键词') return new Promise(resolve => { finishSlow = resolve })
      const items = q === '早期项目' ? [row(81, '早期项目')] : [row(1, '最近条目')]
      return Promise.resolve({ data: { items } })
    })
    const wrapper = await mountView('/student/notifications?tab=appeals&apply=1')
    onTestFinished(() => wrapper.unmount())
    await flushPromises()
    const search = wrapper.get('#appeal-candidate-search')
    await search.setValue('旧关键词')
    await vi.advanceTimersByTimeAsync(350)
    expect(appeals.candidates).toHaveBeenLastCalledWith({ kind: 'submission', q: '旧关键词' })
    expect(search.element.disabled).toBe(false)
    await search.setValue('早')
    await search.setValue('早期项目')
    await vi.advanceTimersByTimeAsync(350)
    await flushPromises()
    expect(appeals.candidates).not.toHaveBeenCalledWith(expect.objectContaining({ q: '早' }))
    finishSlow({ data: { items: [row(2, '过期响应')] } })
    await flushPromises()
    expect(wrapper.get('.candidate-option').text()).toContain('早期项目')
    await wrapper.get('.candidate-option').trigger('click')
    expect(wrapper.get('#manual-appeal-id').element.value).toBe('81')
    await search.setValue('')
    await flushPromises()
    expect(appeals.candidates).toHaveBeenLastCalledWith({ kind: 'submission' })
    expect(wrapper.get('.candidate-option').text()).toContain('最近条目')
  })

  it('S07：支持按关键词搜索并点选可申诉记录，以及路由参数自动预填', async ({ onTestFinished }) => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    onTestFinished(() => vi.useRealTimers())
    api.list.mockResolvedValue({ data: { items: [], unread_count: 0 } })
    appeals.mine.mockResolvedValue({ data: { items: [] } })
    const items = [
      {
        target_kind: 'submission',
        target_id: 301,
        title: '向量标准化',
        subtitle: '概率论与数理统计实验 · 项目模块作业',
        course_title: '概率论与数理统计实验',
        score: 76,
        score_max: 100,
        graded_at: '2026-12-22T08:00:00Z',
        eligible: true,
        ineligible_reason: null,
      },
      {
        target_kind: 'submission',
        target_id: 302,
        title: '旧作业提交',
        subtitle: '已超期课程',
        course_title: '已超期课程',
        score: 60,
        score_max: 100,
        graded_at: '2026-11-01T08:00:00Z',
        eligible: false,
        ineligible_reason: '已超过 7 天申请期',
      },
    ]
    appeals.candidates = vi.fn(({ q }) => Promise.resolve({ data: {
      items: q ? items.filter(item => item.title.includes(q)) : items,
    } }))

    // 1) 从详情页携带 query 自动预填并打开抽屉
    const wrapper = await mountView('/student/notifications?tab=appeals&apply=1&target_kind=submission&target_id=77')
    await flushPromises()
    expect(wrapper.get('#manual-appeal-id').element.value).toBe('77')
    expect(appeals.candidates).toHaveBeenCalledWith({ kind: 'submission' })

    // 2) 搜索并选择候选项，自动带入记录 ID
    await wrapper.get('#appeal-candidate-search').setValue('向量')
    await vi.advanceTimersByTimeAsync(350)
    await flushPromises()
    expect(appeals.candidates).toHaveBeenLastCalledWith({ kind: 'submission', q: '向量' })
    const options = wrapper.findAll('.candidate-option')
    expect(options).toHaveLength(1)
    expect(options[0].text()).toContain('向量标准化')
    await options[0].trigger('click')
    expect(wrapper.get('#manual-appeal-id').element.value).toBe('301')

    // 3) 清空搜索查看超期不可选项处于禁用态
    await wrapper.get('#appeal-candidate-search').setValue('')
    await flushPromises()
    const allOptions = wrapper.findAll('.candidate-option')
    expect(allOptions).toHaveLength(2)
    expect(allOptions[1].element.disabled).toBe(true)
    expect(allOptions[1].text()).toContain('已超过 7 天申请期')
    wrapper.getComponent({ name: 'WsSelect' }).vm.$emit('update:modelValue', 'exam_answer')
    await flushPromises()
    expect(wrapper.get('#manual-appeal-id').element.value).toBe('')
    expect(appeals.candidates).toHaveBeenLastCalledWith({ kind: 'exam_answer' })
    wrapper.unmount()
  })
})
