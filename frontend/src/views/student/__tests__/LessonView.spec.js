// 学生课时页：本地视频播放器、外链按钮、错误态与重试
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { reactive } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

// 每个测试结束后卸载组件，避免残留 watcher 监听共享路由状态
enableAutoUnmount(afterEach)

const routerState = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }))
const routeState = vi.hoisted(() => ({ params: { id: '7', lid: '701' }, query: {} }))

vi.mock('vue-router', async (importOriginal) => {
  const actual = await importOriginal()
  const { reactive } = await import('vue')
  // 路由参数使用 reactive 包装：测试中修改 paramsProxy 可触发组件内 watch
  const params = reactive(routeState.params)
  routeState.paramsProxy = params
  return {
    ...actual,
    useRouter: () => ({ push: routerState.push, replace: routerState.replace }),
    useRoute: () => ({ params, query: routeState.query, path: '/student/courses/7/lessons/701' }),
  }
})

const coursesMock = vi.hoisted(() => ({
  get: vi.fn(),
  getChapters: vi.fn(),
  getLesson: vi.fn(),
  getLessonVideoPlaybackUrl: vi.fn(),
}))
const toastMock = vi.hoisted(() => ({ showToast: vi.fn() }))
const progressMock = vi.hoisted(() => ({
  start: vi.fn(),
  complete: vi.fn(),
  revert: vi.fn(),
  getCourse: vi.fn(),
}))

vi.mock('../../../api/courses.js', () => ({ coursesAPI: coursesMock }))
vi.mock('../../../stores/app.js', () => ({ useAppStore: () => toastMock }))
vi.mock('../../../api/progress.js', () => ({ progressAPI: progressMock }))
vi.mock('../../../components/common/CodeBlock.vue', () => ({
  default: { template: '<div class="code-block" />' },
}))

import LessonView from '../LessonView.vue'

const course = { id: 7, title: '机器学习导论', status: 'published' }

function videoLesson(overrides = {}) {
  return {
    id: 701,
    chapter_id: 70,
    title: '视频课',
    content_type: 'video',
    video_source: 'upload',
    video_url: null,
    video_filename: 'demo.mp4',
    video_size: 1024,
    ...overrides,
  }
}

async function mountPage(lessons) {
  coursesMock.get.mockResolvedValue({ data: course })
  coursesMock.getChapters.mockResolvedValue({
    data: [{ id: 70, title: '第一章', order_index: 0, lessons }],
  })
  const wrapper = mount(LessonView, {
    global: { stubs: { AppLayout: { template: '<div><slot /></div>' } } },
  })
  await flushPromises()
  return wrapper
}

describe('LessonView 本地视频播放', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    routeState.params.lid = '701'
    routeState.query = {}
    coursesMock.getLesson.mockRejectedValue({ response: { status: 404 } })
    progressMock.start.mockResolvedValue({ data: { status: 'in_progress' } })
    progressMock.complete.mockResolvedValue({ data: { status: 'completed' } })
    progressMock.revert.mockResolvedValue({ data: { status: 'in_progress' } })
    progressMock.getCourse.mockResolvedValue({ data: { items: [] } })
  })

  it('本地来源调用播放 URL 接口并渲染带 controls 的 video', async () => {
    coursesMock.getLessonVideoPlaybackUrl.mockResolvedValue({
      data: { url: 'http://testserver/media?v=1' },
    })
    const wrapper = await mountPage([videoLesson()])

    expect(coursesMock.getLessonVideoPlaybackUrl).toHaveBeenCalledWith(701)
    const video = wrapper.find('video.lesson-video-player')
    expect(video.exists()).toBe(true)
    expect(video.attributes('controls')).toBeDefined()
    expect(video.attributes('src')).toBe('http://testserver/media?v=1')
  })

  it('外链来源不调用播放接口，仍渲染安全外链按钮', async () => {
    const wrapper = await mountPage([
      videoLesson({ video_source: 'external', video_url: 'https://v.example.com/x.mp4' }),
    ])

    expect(coursesMock.getLessonVideoPlaybackUrl).not.toHaveBeenCalled()
    const link = wrapper.find('a.btn-primary')
    expect(link.attributes('href')).toBe('https://v.example.com/x.mp4')
    expect(link.attributes('rel')).toBe('noopener noreferrer')
    expect(wrapper.find('video.lesson-video-player').exists()).toBe(false)
  })

  it('没有任何来源显示视频暂不可用', async () => {
    const wrapper = await mountPage([
      videoLesson({ video_source: 'external', video_url: null, video_filename: null }),
    ])
    expect(wrapper.text()).toContain('视频暂不可用')
  })

  it('播放 URL 加载失败显示明确错误与重新加载按钮', async () => {
    coursesMock.getLessonVideoPlaybackUrl.mockRejectedValue({ response: { status: 403 } })
    const wrapper = await mountPage([videoLesson()])

    expect(wrapper.find('.video-error').exists()).toBe(true)
    expect(wrapper.text()).toContain('视频加载失败')

    // 手动重试成功
    coursesMock.getLessonVideoPlaybackUrl.mockResolvedValue({
      data: { url: 'http://testserver/media?v=2' },
    })
    const retryBtn = wrapper.findAll('.video-error button').find((b) => b.text().includes('重新加载视频'))
    await retryBtn.trigger('click')
    await flushPromises()
    expect(wrapper.find('video.lesson-video-player').attributes('src')).toBe('http://testserver/media?v=2')
  })

  it('媒体 error 仅自动重新获取一次签名地址，第二次显示错误', async () => {
    coursesMock.getLessonVideoPlaybackUrl.mockResolvedValue({
      data: { url: 'http://testserver/media?v=1' },
    })
    const wrapper = await mountPage([videoLesson()])

    // 第一次媒体错误：自动刷新一次
    await wrapper.find('video.lesson-video-player').trigger('error')
    await flushPromises()
    expect(coursesMock.getLessonVideoPlaybackUrl).toHaveBeenCalledTimes(2)

    // 第二次媒体错误：不再自动刷新，显示错误
    await wrapper.find('video.lesson-video-player').trigger('error')
    await flushPromises()
    expect(coursesMock.getLessonVideoPlaybackUrl).toHaveBeenCalledTimes(2)
    expect(wrapper.find('.video-error').exists()).toBe(true)
  })

  it('路由切换课时后清空旧签名地址', async () => {
    coursesMock.getLessonVideoPlaybackUrl.mockResolvedValue({
      data: { url: 'http://testserver/media?v=old' },
    })
    const wrapper = await mountPage([
      videoLesson(),
      videoLesson({ id: 702, video_source: 'external', video_url: 'https://v.example.com/y.mp4' }),
    ])
    expect(wrapper.find('video.lesson-video-player').attributes('src')).toBe('http://testserver/media?v=old')

    // 切到外链课时：旧签名地址应被清空，且不为新课时请求播放地址
    routeState.paramsProxy.lid = '702'
    await flushPromises()
    expect(coursesMock.getLessonVideoPlaybackUrl).toHaveBeenCalledTimes(1)
    expect(wrapper.find('video.lesson-video-player').exists()).toBe(false)
    expect(wrapper.find('a.btn-primary').exists()).toBe(true)

    // 切回本地视频课时：重新获取签名
    routeState.paramsProxy.lid = '701'
    await flushPromises()
    expect(coursesMock.getLessonVideoPlaybackUrl).toHaveBeenCalledTimes(2)
    expect(wrapper.find('video.lesson-video-player').exists()).toBe(true)
  })

  it('同一用户访问另一个课程的课时 ID 时，拒绝把课时挂到当前课程', async () => {
    coursesMock.getLesson.mockResolvedValue({ data: videoLesson({ chapter_id: 88 }) })
    const wrapper = await mountPage([])
    expect(wrapper.text()).toContain('课时不存在')
    expect(coursesMock.getLessonVideoPlaybackUrl).not.toHaveBeenCalled()
    expect(progressMock.start).not.toHaveBeenCalled()
  })

  it('从普通课时切换 Notebook 时保留授课实例，普通课时的进度也写入同一实例', async () => {
    routeState.query = { offering_id: '42' }
    const wrapper = await mountPage([
      videoLesson({ video_source: 'external' }),
      videoLesson({ id: 702, content_type: 'notebook' }),
    ])
    expect(progressMock.start).toHaveBeenCalledWith(701, '42')

    routeState.paramsProxy.lid = '702'
    await flushPromises()
    expect(routerState.replace).toHaveBeenCalledWith({
      path: '/student/courses/7/notebook/702',
      query: { offering_id: '42' },
    })
    expect(progressMock.start).toHaveBeenCalledWith(702, '42')
    wrapper.unmount()
  })

  it('组件卸载时清理待执行的 TOC 定时器', async () => {
    vi.useFakeTimers()
    const querySelectorAll = vi.spyOn(document, 'querySelectorAll')
    try {
      const wrapper = await mountPage([videoLesson({ content: '## 目录标题' })])
      expect(vi.getTimerCount()).toBeGreaterThan(0)

      querySelectorAll.mockClear()
      wrapper.unmount()
      vi.runAllTimers()

      expect(querySelectorAll).not.toHaveBeenCalledWith('.lesson-content')
    } finally {
      querySelectorAll.mockRestore()
      vi.clearAllTimers()
      vi.useRealTimers()
    }
  })

  it('在 nextTick 执行前卸载时不再创建 TOC 定时器', async () => {
    vi.useFakeTimers()
    const querySelectorAll = vi.spyOn(document, 'querySelectorAll')
    try {
      coursesMock.get.mockResolvedValue({ data: course })
      coursesMock.getChapters.mockResolvedValue({ data: [] })
      const wrapper = mount(LessonView, {
        global: { stubs: { AppLayout: { template: '<div><slot /></div>' } } },
      })

      wrapper.unmount()
      await flushPromises()
      vi.runAllTimers()

      expect(querySelectorAll).not.toHaveBeenCalledWith('.lesson-content')
    } finally {
      querySelectorAll.mockRestore()
      vi.clearAllTimers()
      vi.useRealTimers()
    }
  })

  it('S05 注入左侧章节目录并与显式完成/撤回同步（打开不自动完成）', async () => {
    coursesMock.get.mockResolvedValue({ data: course })
    coursesMock.getChapters.mockResolvedValue({
      data: [{
        id: 70,
        title: '第一章 基础',
        order_index: 0,
        lessons: [
          { id: 701, chapter_id: 70, title: '第一课', content_type: 'markdown', content: '## 标题\n\n安全正文<script>alert(1)</script>' },
          { id: 702, chapter_id: 70, title: '第二课', content_type: 'markdown', content: '后续内容' },
        ],
      }],
    })
    const dismiss = vi.fn()
    const wrapper = mount(LessonView, {
      global: {
        stubs: {
          AppLayout: {
            setup() {
              return { dismiss }
            },
            template: '<div><aside class="side-slot"><slot name="sidebar" :dismiss="dismiss" /></aside><main><slot /></main></div>',
          },
        },
      },
    })
    await flushPromises()

    // 侧栏目录渲染且当前课时激活
    const sideLinks = wrapper.findAll('.side-slot .toc-lesson-link')
    expect(sideLinks).toHaveLength(2)
    expect(sideLinks[0].attributes('aria-current')).toBe('page')
    // Markdown 安全渲染，无 script 标签
    expect(wrapper.find('.lesson-content script').exists()).toBe(false)
    expect(wrapper.text()).toContain('安全正文')
    // 打开仅调用 start，不调用 complete
    expect(progressMock.start).toHaveBeenCalledWith(701, undefined)
    expect(progressMock.complete).not.toHaveBeenCalled()

    // 显式完成与撤回
    await wrapper.get('.nav-complete').trigger('click')
    await flushPromises()
    expect(progressMock.complete).toHaveBeenCalledWith(701, undefined)
    expect(wrapper.text()).toContain('本课时已完成')

    await wrapper.get('.nav-complete').trigger('click')
    await flushPromises()
    expect(progressMock.revert).toHaveBeenCalledWith(701, undefined)
    expect(wrapper.text()).toContain('标记为已完成')

    // 点击侧栏下一课触发 dismiss 并跳转
    await sideLinks[1].trigger('click')
    expect(dismiss).toHaveBeenCalled()
    expect(routerState.push).toHaveBeenCalledWith('/student/courses/7/lessons/702')
  })

  function lessonRow(id = 701) {
    return { id, chapter_id: 70, title: `第 ${id} 课`, content_type: 'markdown', content: '正文' }
  }

  function mountWithDirectory() {
    coursesMock.get.mockResolvedValue({ data: course })
    coursesMock.getChapters.mockResolvedValue({
      data: [{ id: 70, title: '第一章', order_index: 0, lessons: [lessonRow(), lessonRow(702)] }],
    })
    return mount(LessonView, {
      global: { stubs: { AppLayout: { template: '<div><aside><slot name="sidebar" /></aside><main><slot /></main></div>' } } },
    })
  }

  function deferred() {
    let resolve
    const promise = new Promise(r => { resolve = r })
    return { promise, resolve }
  }

  it.each([
    ['完成', 'in_progress', 'completed', false],
    ['撤回', 'completed', 'in_progress', true],
  ])('全课快照迟到，不能抹掉已确认的%s；仍要导入其他课时标记', async (_, initial, final, wasDone) => {
    const slow = deferred()
    progressMock.getCourse.mockReturnValueOnce(slow.promise)
    progressMock.start.mockResolvedValueOnce({ data: { status: initial } })
    const wrapper = mountWithDirectory()
    await flushPromises()
    await wrapper.get('.nav-complete').trigger('click')
    await flushPromises()
    expect(final === 'completed' ? progressMock.complete : progressMock.revert).toHaveBeenCalledWith(701, undefined)
    const items = [{ lesson_id: 702, status: 'completed' }]
    if (wasDone) items.push({ lesson_id: 701, status: 'completed' })
    slow.resolve({ data: { items } })
    await flushPromises()
    const links = wrapper.findAll('aside .toc-lesson-link')
    expect(links[0].classes().includes('is-completed')).toBe(final === 'completed')
    expect(links[1].classes()).toContain('is-completed')
  })

  it('同课切换教学班立即清除旧班标记，切回后不接受中途班级的迟到响应', async () => {
    routeState.query = reactive({ offering_id: '42' })
    const mid = deferred()
    progressMock.getCourse
      .mockResolvedValueOnce({ data: { items: [{ lesson_id: 702, status: 'completed' }] } })
      .mockReturnValueOnce(mid.promise)
      .mockResolvedValueOnce({ data: { items: [{ lesson_id: 702, status: 'completed' }] } })
    const wrapper = mountWithDirectory()
    await flushPromises()
    const marked = () => wrapper.findAll('aside .is-completed').map(node => node.text())
    expect(marked()).toHaveLength(1)
    routeState.query.offering_id = '43'
    await flushPromises()
    expect.soft(marked()).toEqual([])
    routeState.query.offering_id = '42'
    await flushPromises()
    mid.resolve({ data: { items: [{ lesson_id: 701, status: 'completed' }] } })
    await flushPromises()
    const links = wrapper.findAll('aside .toc-lesson-link')
    expect(links[0].classes()).not.toContain('is-completed')
    expect(links[1].classes()).toContain('is-completed')
    expect(progressMock.getCourse.mock.calls.map(([, offering]) => offering)).toEqual(['42', '43', '42'])
  })

  it('非 403/404 请求失败展示加载课时失败并支持重试，而非误报课时不存在', async () => {
    coursesMock.get.mockRejectedValueOnce(new Error('network'))
    coursesMock.getChapters.mockRejectedValueOnce(new Error('network'))
    const wrapper = mount(LessonView, {
      global: { stubs: { AppLayout: { template: '<div><slot /></div>' } } },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('加载课时失败')
    expect(wrapper.text()).not.toContain('课时不存在')

    coursesMock.get.mockResolvedValueOnce({ data: course })
    coursesMock.getChapters.mockResolvedValueOnce({
      data: [{ id: 70, title: '第一章', order_index: 0, lessons: [{ id: 701, chapter_id: 70, title: '恢复的课时', content_type: 'markdown', content: 'ok' }] }],
    })
    await wrapper.get('.retry-btn').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('恢复的课时')
  })
})
