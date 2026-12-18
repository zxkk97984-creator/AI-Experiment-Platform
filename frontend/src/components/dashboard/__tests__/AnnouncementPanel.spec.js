import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'

import AnnouncementPanel from '../AnnouncementPanel.vue'

const NOW = Date.parse('2026-12-17T12:00:00Z')

const notice = (overrides = {}) => ({
  id: 1,
  title: '实验课机房调整',
  content: '本周实验课调整到 A302。',
  priority: 'important',
  scope: 'course',
  course_id: 2,
  course_title: '机器学习导论',
  offering_id: null,
  offering_name: null,
  author_name: '王老师',
  published_at: '2026-12-17T04:00:00Z',
  expires_at: null,
  is_read: false,
  ...overrides,
})

const baseProps = { announcements: [], loading: false, error: false, canPublish: false, now: NOW }

describe('AnnouncementPanel', () => {
  it('加载态展示占位并标记忙碌', () => {
    const wrapper = mount(AnnouncementPanel, {
      props: { ...baseProps, loading: true },
    })
    expect(wrapper.find('[aria-busy="true"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('加载中')
  })

  it('错误态可点击重试', async () => {
    const wrapper = mount(AnnouncementPanel, {
      props: { ...baseProps, error: true },
    })
    expect(wrapper.get('[role="alert"]').exists()).toBe(true)
    await wrapper.get('.retry-btn').trigger('click')
    expect(wrapper.emitted('retry')).toHaveLength(1)
  })

  it('空态如实展示无公告', () => {
    const wrapper = mount(AnnouncementPanel, { props: baseProps })
    expect(wrapper.text()).toContain('暂无公告')
  })

  it('有数据时展示标题、纯文本内容、课程来源、受众与未读状态', () => {
    const wrapper = mount(AnnouncementPanel, {
      props: { ...baseProps, announcements: [notice()] },
    })
    expect(wrapper.text()).toContain('实验课机房调整')
    expect(wrapper.text()).toContain('本周实验课调整到 A302。')
    expect(wrapper.get('.notice-content').text()).toBe('本周实验课调整到 A302。')
    // Bodies are rendered as plain text, never as HTML from the server.
    expect(wrapper.get('.notice-content').html()).not.toContain('<p>')
    const meta = wrapper.get('.notice-meta').text()
    expect(meta).toContain('机器学习导论')
    expect(meta).toContain('课程公告')
    expect(meta).toContain('受众：课程范围学生')
    expect(meta).toContain('王老师')
    expect(wrapper.text()).toContain('未读 1 条')
    expect(wrapper.get('.read-state').text()).toBe('未读')
    expect(wrapper.get('.priority-tag').text()).toBe('重要')
    // Real teacher audience boundary: course notice is never labelled 教学班.
    expect(meta).not.toContain('教学班')
  })

  it.each(['机器学习导论', null])('班级公告显示真实来源与教学班受众，不会被标成全局：%s', (courseTitle) => {
    const wrapper = mount(AnnouncementPanel, {
      props: {
        ...baseProps,
        announcements: [notice({ scope: 'offering', course_title: courseTitle, offering_id: 11, offering_name: '大数据1班' })],
      },
    })
    const source = wrapper.get('.notice-meta').text()
    expect(source).toContain('班级公告')
    if (courseTitle) expect(source).toContain(courseTitle)
    expect(source).toContain('受众：教学班（大数据1班）学生')
    expect(source).not.toContain('全局')
  })

  it('全局公告展示全局来源与全体受众', () => {
    const wrapper = mount(AnnouncementPanel, {
      props: { ...baseProps, announcements: [notice({ scope: 'global', course_title: null, course_id: null })] },
    })
    expect(wrapper.get('.notice-meta').text()).toContain('全局公告')
    expect(wrapper.get('.notice-meta').text()).toContain('受众：全体学生')
  })

  it('未读公告有标记与文字，点击标记已读 emit mark-read 恰好一次', async () => {
    const wrapper = mount(AnnouncementPanel, {
      props: { ...baseProps, announcements: [notice()] },
    })
    expect(wrapper.find('.unread-dot').exists()).toBe(true)
    expect(wrapper.get('.notice-item').classes()).toContain('unread')
    await wrapper.get('.mark-read-btn').trigger('click')
    expect(wrapper.emitted('mark-read')).toHaveLength(1)
    expect(wrapper.emitted('mark-read')[0][0].id).toBe(1)
  })

  it('已读公告无未读标记，显示已读且未读数为 0', () => {
    const wrapper = mount(AnnouncementPanel, {
      props: { ...baseProps, announcements: [notice({ is_read: true })] },
    })
    expect(wrapper.find('.unread-dot').exists()).toBe(false)
    expect(wrapper.find('.mark-read-btn').exists()).toBe(false)
    expect(wrapper.get('.read-state').text()).toBe('已读')
    expect(wrapper.text()).toContain('未读 0 条')
  })

  it('尚未生效的公告不展示为已发布；已到期公告不进入列表，并说明隐藏数量', () => {
    const wrapper = mount(AnnouncementPanel, {
      props: {
        ...baseProps,
        announcements: [
          notice({ id: 1 }),
          notice({ id: 2, title: '未来才生效的公告', published_at: '2026-12-17T12:00:01Z' }),
          notice({ id: 3, title: '已经过期的公告', expires_at: '2026-12-17T11:59:59Z' }),
        ],
      },
    })
    expect(wrapper.text()).toContain('实验课机房调整')
    expect(wrapper.text()).not.toContain('未来才生效的公告')
    expect(wrapper.text()).not.toContain('已经过期的公告')
    expect(wrapper.text()).toContain('共 1 条 · 未读 1 条')
    expect(wrapper.get('.suppressed-note').text()).toContain('另有 2 条公告尚未生效或已过期，未展示')
  })

  it('生效边界：published_at 等于当前时刻可见，到期点等于当前时刻不可见', () => {
    const wrapper = mount(AnnouncementPanel, {
      props: {
        ...baseProps,
        announcements: [
          notice({ id: 1, title: '此刻生效', published_at: '2026-12-17T12:00:00Z' }),
          notice({ id: 2, title: '此刻到期', published_at: '2026-12-17T04:00:00Z', expires_at: '2026-12-17T12:00:00Z' }),
          notice({ id: 3, title: '尚未到期', published_at: '2026-12-17T04:00:00Z', expires_at: '2026-12-17T12:00:01Z' }),
        ],
      },
    })
    expect(wrapper.text()).toContain('此刻生效')
    expect(wrapper.text()).toContain('尚未到期')
    expect(wrapper.text()).not.toContain('此刻到期')
    expect(wrapper.text()).toContain('另有 1 条公告尚未生效或已过期')
  })

  it('全部公告尚未生效时如实展示暂无已生效公告，不显示标题内容', () => {
    const wrapper = mount(AnnouncementPanel, {
      props: {
        ...baseProps,
        announcements: [notice({ id: 9, title: '期末上机考试安排', published_at: '2026-12-24T09:00:00Z' })],
      },
    })
    expect(wrapper.text()).toContain('暂无已生效公告')
    expect(wrapper.text()).not.toContain('期末上机考试安排')
    expect(wrapper.text()).toContain('另有 1 条公告尚未生效或已过期')
  })

  it('canPublish 时展示发布控件并 emit publish；false 时隐藏', async () => {
    const wrapper = mount(AnnouncementPanel, {
      props: { ...baseProps, canPublish: true },
    })
    await wrapper.get('.publish-btn').trigger('click')
    expect(wrapper.emitted('publish')).toHaveLength(1)
    expect(mount(AnnouncementPanel, { props: baseProps }).find('.publish-btn').exists()).toBe(false)
  })

  it('showHeader=false 时保留未读汇总与列表，不重复渲染面板标题', () => {
    const wrapper = mount(AnnouncementPanel, {
      props: { ...baseProps, showHeader: false, announcements: [notice()] },
    })
    expect(wrapper.find('.panel-head').exists()).toBe(false)
    expect(wrapper.find('.panel-title').exists()).toBe(false)
    expect(wrapper.text()).toContain('未读 1 条')
    expect(wrapper.text()).toContain('实验课机房调整')
  })
})
