// AppHeader：右侧用户菜单触发器；姓名 + 圆形头像 + chevron；键盘可访问下拉菜单
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import AppHeader from '../AppHeader.vue'
import { useAuthStore } from '../../../stores/auth.js'

const routerState = vi.hoisted(() => ({ push: vi.fn() }))
const searchState = vi.hoisted(() => ({ global: vi.fn() }))

vi.mock('vue-router', async (importOriginal) => {
  const actual = await importOriginal()
  return {
    ...actual,
    useRouter: () => ({ push: routerState.push }),
  }
})

vi.mock('../../../api/search.js', () => ({ searchAPI: searchState }))

describe('AppHeader 用户菜单', () => {
  function mountAs(role = 'student', realName = '测试学生', props = {}) {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.setUser({ id: 1, username: 'student_alice', real_name: realName, role })
    return { wrapper: mount(AppHeader, { props, global: { plugins: [pinia] }, attachTo: document.body }), auth }
  }

  beforeEach(() => {
    localStorage.clear()
    vi.resetAllMocks()
    setActivePinia(createPinia())
    document.body.innerHTML = ''
  })

  it('显示真实姓名、头像图标与下拉箭头', () => {
    const { wrapper } = mountAs('student', '测试学生')
    expect(wrapper.text()).toContain('测试学生')
    // 头像为库图标（user），不是首字母文本
    expect(wrapper.find('.user-avatar svg').exists()).toBe(true)
    // 下箭头 chevron
    expect(wrapper.find('.user-trigger svg').exists()).toBe(true)
  })

  it('学生工作台变体使用专属搜索提示、44px 控件标记与首字头像', () => {
    const { wrapper } = mountAs('student', '林书瑶', { variant: 'student-workspace' })

    expect(wrapper.get('.header').classes()).toContain('student-workspace-header')
    expect(wrapper.get('.header-search input').attributes('placeholder')).toBe('搜索课程、作业、考试')
    expect(wrapper.get('.header-search').classes()).toContain('workspace-control')
    expect(wrapper.get('.notify-btn').classes()).toContain('workspace-control')
    expect(wrapper.get('.user-trigger').classes()).toContain('workspace-control')
    expect(wrapper.get('.user-avatar').text()).toBe('林')
    expect(wrapper.find('.user-avatar svg').exists()).toBe(false)
  })

  it('教师工作台变体使用教师搜索提示、工作台控件与首字头像', () => {
    const { wrapper } = mountAs('teacher', '张明远', { variant: 'teacher-workspace' })

    expect(wrapper.get('.header').classes()).toContain('teacher-workspace-header')
    expect(wrapper.get('.header-search input').attributes('placeholder')).toBe('搜索课程、作业、学生、提交')
    expect(wrapper.get('.header-search').classes()).toContain('workspace-control')
    expect(wrapper.get('.user-avatar').text()).toBe('张')
    expect(wrapper.find('.user-avatar svg').exists()).toBe(false)
  })

  it('点击触发器打开键盘可访问菜单', async () => {
    const { wrapper } = mountAs()
    const trigger = wrapper.get('.user-trigger')
    expect(trigger.attributes('aria-haspopup')).toBe('menu')
    expect(trigger.attributes('aria-expanded')).toBe('false')
    await trigger.trigger('click')
    expect(trigger.attributes('aria-expanded')).toBe('true')
    expect(wrapper.find('.user-menu').exists()).toBe(true)
    expect(wrapper.text()).toContain('测试学生')
    expect(wrapper.text()).toContain('学生')
  })

  it('Escape 关闭菜单', async () => {
    const { wrapper } = mountAs()
    await wrapper.get('.user-trigger').trigger('click')
    expect(wrapper.find('.user-menu').exists()).toBe(true)
    await wrapper.get('.user-trigger').trigger('keydown', { key: 'Escape' })
    expect(wrapper.find('.user-menu').exists()).toBe(false)
  })

  it('外部点击关闭菜单', async () => {
    const { wrapper } = mountAs()
    await wrapper.get('.user-trigger').trigger('click')
    expect(wrapper.find('.user-menu').exists()).toBe(true)
    document.dispatchEvent(new Event('pointerdown'))
    await wrapper.vm.$nextTick()
    expect(wrapper.find('.user-menu').exists()).toBe(false)
  })

  it('打开菜单后焦点移入首个菜单项（TASK-024）', async () => {
    const { wrapper } = mountAs()
    const trigger = wrapper.get('.user-trigger')
    trigger.element.focus()
    await trigger.trigger('click')
    await wrapper.vm.$nextTick()
    const firstItem = wrapper.get('.user-menu [role="menuitem"]')
    expect(firstItem.text()).toContain('个人中心')
    expect(document.activeElement).toBe(firstItem.element)
  })

  it('Escape 关闭菜单后焦点恢复到触发器（TASK-024）', async () => {
    const { wrapper } = mountAs()
    const trigger = wrapper.get('.user-trigger')
    trigger.element.focus()
    await trigger.trigger('click')
    await wrapper.vm.$nextTick()
    await trigger.trigger('keydown', { key: 'Escape' })
    await wrapper.vm.$nextTick()
    expect(wrapper.find('.user-menu').exists()).toBe(false)
    expect(document.activeElement).toBe(trigger.element)
  })

  it('外部点击关闭菜单后焦点恢复到触发器（TASK-024）', async () => {
    const { wrapper } = mountAs()
    const trigger = wrapper.get('.user-trigger')
    trigger.element.focus()
    await trigger.trigger('click')
    await wrapper.vm.$nextTick()
    document.dispatchEvent(new Event('pointerdown'))
    await wrapper.vm.$nextTick()
    expect(wrapper.find('.user-menu').exists()).toBe(false)
    expect(document.activeElement).toBe(trigger.element)
  })

  it('保留原生 Tab/Enter/Space 按钮语义（TASK-024）', async () => {
    const { wrapper } = mountAs()
    const trigger = wrapper.get('.user-trigger')
    // 触发器为真实按钮，Enter/Space 的点击合成由浏览器原生处理，组件不拦截
    expect(trigger.element.tagName).toBe('BUTTON')
    expect(trigger.attributes('type')).toBe('button')
    await trigger.trigger('keydown', { key: 'Enter' })
    expect(trigger.attributes('aria-expanded')).toBe('false')
    await trigger.trigger('click')
    expect(trigger.attributes('aria-expanded')).toBe('true')
  })

  it('搜索输入 300ms 防抖，过短关键词不发请求', async () => {
    vi.useFakeTimers()
    searchState.global.mockResolvedValue({ data: { courses: [] } })
    const { wrapper } = mountAs()
    const input = wrapper.get('.header-search input')

    await input.setValue('机')
    await vi.advanceTimersByTimeAsync(300)
    expect(searchState.global).not.toHaveBeenCalled()

    await input.setValue('机器')
    await input.setValue('机器学习')
    expect(searchState.global).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(300)
    expect(searchState.global).toHaveBeenCalledTimes(1)
    expect(searchState.global).toHaveBeenCalledWith('机器学习', expect.any(Object))
    vi.useRealTimers()
  })

  it('新搜索中止尚未返回的旧请求', async () => {
    vi.useFakeTimers()
    let firstSignal
    searchState.global
      .mockImplementationOnce((q, config) => {
        firstSignal = config.signal
        return new Promise(() => {})
      })
      .mockResolvedValueOnce({ data: { courses: [] } })
    const { wrapper } = mountAs()
    const input = wrapper.get('.header-search input')

    await input.setValue('第一次查询')
    await vi.advanceTimersByTimeAsync(300)
    expect(searchState.global).toHaveBeenCalledTimes(1)
    expect(firstSignal.aborted).toBe(false)

    await input.setValue('第二次查询')
    await vi.advanceTimersByTimeAsync(300)
    expect(searchState.global).toHaveBeenCalledTimes(2)
    expect(firstSignal.aborted).toBe(true)
    vi.useRealTimers()
  })

  describe('全局搜索', () => {
    const rows = { data: { submissions: [
      { id: 1, title: '实验记录', route: '/student/history/experiment/1' },
      { id: 1, title: '作业记录', route: '/student/submissions/1' },
    ] } }
    let wrapper, input
    beforeEach(() => {
      vi.useFakeTimers()
      searchState.global.mockResolvedValue(rows)
      wrapper = mountAs().wrapper
      input = wrapper.get('.header-search input')
      input.element.focus()
    })
    afterEach(() => { wrapper.unmount(); vi.useRealTimers() })

    it('防抖内按回车立即查询一次；离开后不重开下拉', async () => {
      await input.setValue('查询记录')
      await input.trigger('keydown.enter')
      expect(searchState.global).toHaveBeenCalledOnce()
      await vi.advanceTimersByTimeAsync(350)
      expect(searchState.global).toHaveBeenCalledOnce()
      await input.setValue('第二次')
      input.element.blur()
      await vi.advanceTimersByTimeAsync(350)
      expect(searchState.global).toHaveBeenCalledOnce()
      expect(wrapper.find('[role=listbox]').exists()).toBe(false)
    })

    it('输入新词时立即取消旧请求，不在防抖窗口展示旧结果', async () => {
      let finishOld
      searchState.global.mockReturnValueOnce(new Promise(resolve => { finishOld = resolve }))
      await input.setValue('上一次')
      await vi.advanceTimersByTimeAsync(300)
      const { signal } = searchState.global.mock.calls[0][1]
      await input.setValue('这一次')
      finishOld(rows)
      await vi.advanceTimersByTimeAsync(100)
      expect(signal.aborted).toBe(true)
      expect(wrapper.find('.search-result').exists()).toBe(false)
      await vi.advanceTimersByTimeAsync(200)
      expect(wrapper.findAll('.search-result')).toHaveLength(2)
      await input.setValue('新查询')
      expect(wrapper.find('.search-result').exists()).toBe(false)
      await input.trigger('keydown.esc')
      await vi.advanceTimersByTimeAsync(350)
      expect(searchState.global).toHaveBeenCalledTimes(2)
      expect(wrapper.find('[role=listbox]').exists()).toBe(false)
    })

    it.each(rows.data.submissions)('同号的 $title 可通过聚焦及原生点击独立打开', async row => {
      await input.setValue('记录')
      await vi.advanceTimersByTimeAsync(300)
      const option = wrapper.findAll('.search-result').find(item => item.text().includes(row.title))
      option.element.focus()
      await vi.advanceTimersByTimeAsync(200)
      expect(document.activeElement).toBe(option.element)
      await option.trigger('click')
      expect(routerState.push).toHaveBeenCalledOnce()
      expect(routerState.push).toHaveBeenCalledWith(row.route)
      expect(wrapper.find('[role=listbox]').exists()).toBe(false)
    })

    it('同名学员可同时核对学号和课程班级', async () => {
      searchState.global.mockResolvedValueOnce({ data: { students: [
        { id: 2, title: '同学', subtitle: 'NO-22', meta: '机器学习 · 实验二班', route: '/teacher/classes?offering_id=9&student_id=2' },
      ] } })
      await input.setValue('同学')
      await vi.advanceTimersByTimeAsync(300)
      expect(wrapper.get('.search-result small').text()).toBe('NO-22 · 机器学习 · 实验二班')
    })

    it('输入法确认字符时不提前查询，失败后可回车重试', async () => {
      searchState.global.mockRejectedValueOnce(new Error('offline'))
      await input.setValue('选词')
      input.element.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', isComposing: true, bubbles: true }))
      expect(searchState.global).not.toHaveBeenCalled()
      await vi.advanceTimersByTimeAsync(300)
      expect(wrapper.get('.search-note').text()).toContain('搜索失败')
      await input.trigger('keydown.enter')
      await vi.advanceTimersByTimeAsync(0)
      expect(wrapper.findAll('.search-result')).toHaveLength(2)
    })
  })

  it('退出是唯一状态改变动作并路由到 /login', async () => {
    const { wrapper, auth } = mountAs()
    await wrapper.get('.user-trigger').trigger('click')
    const logoutSpy = vi.spyOn(auth, 'logout').mockImplementation(() => {})
    const logoutBtn = wrapper.findAll('.user-menu button').find((b) => b.text().includes('退出'))
    expect(logoutBtn).toBeTruthy()
    await logoutBtn.trigger('click')
    expect(logoutSpy).toHaveBeenCalled()
    expect(routerState.push).toHaveBeenCalledWith('/login')
  })
})
