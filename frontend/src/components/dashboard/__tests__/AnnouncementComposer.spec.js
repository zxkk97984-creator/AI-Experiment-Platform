import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const createMock = vi.hoisted(() => ({ create: vi.fn() }))
vi.mock('../../../api/announcements.js', () => ({ announcementsAPI: createMock }))

import AnnouncementComposer from '../AnnouncementComposer.vue'
import TeacherSelect from '../../teacher/ui/TeacherSelect.vue'
import TeacherDateTimeField from '../../teacher/ui/TeacherDateTimeField.vue'

const courses = [
  { id: 2, title: '机器学习导论', code: 'CS101', teacher_id: 1, teacher_name: '王老师' },
  { id: 3, title: '深度学习实践', code: 'CS202', teacher_id: 1, teacher_name: '王老师' },
]
const offerings = [
  {
    id: 11, course_id: 2, course_title: '机器学习导论', class_name: '大数据1班',
    code: 'ML-01', term_name: '2026 秋季', student_count: 46,
  },
  {
    id: 12, course_id: 3, course_title: '深度学习实践', class_name: '智能2班',
    code: 'DL-02', term_name: '2026 秋季', student_count: 30,
  },
]

const wrappers = []

function mountComposer(props = {}) {
  const wrapper = mount(AnnouncementComposer, {
    props: { courses, offerings, defaultCourseId: 2, defaultOfferingId: 11, ...props },
    attachTo: document.body,
  })
  wrappers.push(wrapper)
  return wrapper
}

const overlay = () => document.querySelector('#teacher-overlay-root')
const dialog = () => overlay()?.querySelector('.ta-dialog')
const form = () => overlay()?.querySelector('.composer-form')
const titleInput = () => overlay()?.querySelector('#announcement-title')
const contentInput = () => overlay()?.querySelector('#announcement-content')
const submitButton = () => overlay()?.querySelector('.composer-submit')
const cancelButton = () => overlay()?.querySelector('.composer-cancel')
const expiresInput = () => overlay()?.querySelector('#announcement-expires-at')

async function settle() {
  await flushPromises()
  await nextTick()
  await flushPromises()
}

async function fillDraft(title = '机房调整', content = '本周实验课调整到 A302。') {
  await new DOMWrapper(titleInput()).setValue(title)
  await new DOMWrapper(contentInput()).setValue(content)
  await nextTick()
}

async function submitForm() {
  form().dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
  await settle()
}

function deferred() {
  let resolve
  let reject
  const promise = new Promise((res, rej) => { resolve = res; reject = rej })
  return { promise, resolve, reject }
}

beforeEach(() => {
  vi.clearAllMocks()
  document.body.innerHTML = '<button id="opener">打开</button><div id="teacher-overlay-root"></div>'
  createMock.create.mockReset()
})

afterEach(() => {
  wrappers.splice(0).forEach((wrapper) => {
    try { wrapper.unmount() } catch { /* already removed */ }
  })
  document.body.innerHTML = ''
})

describe('AnnouncementComposer', () => {
  it('使用 TeacherDialog 表单弹窗：标题、焦点与课程范围说明明确', async () => {
    mountComposer()
    await settle()
    expect(dialog()).not.toBeNull()
    expect(dialog().getAttribute('role')).toBe('dialog')
    expect(dialog().getAttribute('aria-modal')).toBe('true')
    expect(dialog().classList.contains('is-form')).toBe(true)
    expect(dialog().querySelector('.ta-dialog-head h2').textContent).toContain('发布课程公告')
    expect(document.activeElement).toBe(titleInput())
    expect(dialog().textContent).toContain('课程范围')
    expect(dialog().textContent).toContain('本课程（机器学习导论）的学生可见，不限于某个教学班。')
    expect(dialog().textContent).toContain('请核对同名课程')
  })

  it('只列出传入的已授权课程/教学班，仅课程时默认并固定为课程范围', async () => {
    const wrapper = mountComposer()
    await settle()
    const selects = wrapper.findAllComponents(TeacherSelect)
    const scopeSelect = selects.find((select) => select.props('ariaLabel') === '发布范围')
    expect(scopeSelect.props('options').map((option) => option.label)).toEqual(['课程范围', '教学班范围'])
    const target = selects.find((select) => select.props('ariaLabel') === '发布到课程')
    expect(target.props('options').map((option) => option.label)).toEqual([
      '机器学习导论 · 课程 CS101', '深度学习实践 · 课程 CS202',
    ])
    // Selected target shows the current course, and its option description preserves the course code.
    expect(target.props('modelValue')).toBe(2)
    expect(target.props('options')[0].description).toContain('课程范围')
    wrapper.unmount()
    wrappers.length = 0
    document.body.innerHTML = '<div id="teacher-overlay-root"></div>'

    mountComposer({ offerings: [] })
    await settle()
    expect(dialog().textContent).toContain('课程范围')
    expect(dialog().textContent).not.toContain('教学班范围：仅所选教学班')
    expect(dialog().textContent).not.toContain('智能2班')
    const scopeButton = dialog().querySelector('.ta-select-wrap button')
    expect(scopeButton.disabled).toBe(true)
  })

  it('仅授权教学班时默认教学班范围，并说明受众边界', async () => {
    mountComposer({ courses: [], offerings: [offerings[0]] })
    await settle()
    expect(dialog().querySelector('.ta-dialog-head h2').textContent).toContain('发布教学班公告')
    expect(dialog().textContent).toContain('教学班范围')
    expect(dialog().textContent).toContain('大数据1班')
    expect(dialog().textContent).toContain('仅所选教学班（机器学习导论 · 大数据1班 · ML-01）的学生可见')
    const selects = wrappers[0].findAllComponents(TeacherSelect)
    const target = selects.find((select) => select.props('ariaLabel') === '发布到教学班')
    expect(target.props('modelValue')).toBe(11)
  })

  it('发布课程公告：提交精确 payload，成功后 emit published 并重置表单', async () => {
    createMock.create.mockResolvedValue({ data: { id: 99 } })
    const wrapper = mountComposer()
    await settle()
    await fillDraft()
    await submitForm()
    expect(createMock.create).toHaveBeenCalledTimes(1)
    expect(createMock.create).toHaveBeenCalledWith({
      title: '机房调整',
      content: '本周实验课调整到 A302。',
      priority: 'normal',
      scope: 'course',
      course_id: 2,
    })
    expect(wrapper.emitted('published')).toHaveLength(1)
    expect(wrapper.emitted('published')[0][0].id).toBe(99)
    expect(titleInput().value).toBe('')
    expect(contentInput().value).toBe('')
  })

  it('切换教学班范围后 payload 使用 offering_id（不带 course_id），并校验优先级', async () => {
    createMock.create.mockResolvedValue({ data: { id: 100 } })
    const wrapper = mountComposer()
    await settle()
    const selects = wrapper.findAllComponents(TeacherSelect)
    const scopeSelect = selects.find((select) => select.props('ariaLabel') === '发布范围')
    await scopeSelect.vm.$emit('update:modelValue', 'offering')
    await settle()
    expect(dialog().querySelector('.ta-dialog-head h2').textContent).toContain('发布教学班公告')
    expect(dialog().textContent).toContain('仅所选教学班（机器学习导论 · 大数据1班 · ML-01）的学生可见')
    const priority = wrapper.findAllComponents(TeacherSelect).find((select) => select.props('ariaLabel') === '优先级')
    await priority.vm.$emit('update:modelValue', 'urgent')
    await nextTick()
    await fillDraft('上机提醒', '请携带学生证。')
    await submitForm()
    expect(createMock.create).toHaveBeenCalledWith({
      title: '上机提醒',
      content: '请携带学生证。',
      priority: 'urgent',
      scope: 'offering',
      offering_id: 11,
    })
    expect(createMock.create.mock.calls[0][0]).not.toHaveProperty('course_id')
  })

  it('过期时间已过时在字段旁即时提示并保留正文，阻止提交且定位到时间字段', async () => {
    const wrapper = mountComposer()
    await settle()
    await fillDraft('机房调整', '正文必须保留。')
    const dateField = wrapper.findComponent(TeacherDateTimeField)
    await dateField.vm.$emit('update:modelValue', new Date(Date.now() - 60 * 1000).toISOString())
    await settle()
    expect(dialog().textContent).toContain('过期时间已过，请选择未来时间或清空。')
    expect(titleInput().value).toBe('机房调整')
    expect(contentInput().value).toBe('正文必须保留。')
    expect(submitButton().disabled).toBe(true)
    await submitForm()
    expect(createMock.create).not.toHaveBeenCalled()
    expect(document.activeElement).toBe(expiresInput())
    expect(expiresInput().getAttribute('aria-invalid')).toBe('true')

    // Clearing the stale value removes the inline error and allows publishing again.
    await dateField.vm.$emit('update:modelValue', null)
    await settle()
    expect(dialog().textContent).not.toContain('过期时间已过')
    expect(submitButton().disabled).toBe(false)
    expect(expiresInput().getAttribute('aria-invalid')).not.toBe('true')
  })

  it('直接键入非法日期在字段旁报错并保留正文，不提交接口', async () => {
    mountComposer()
    await settle()
    await fillDraft('机房调整', '正文保留。')
    const input = new DOMWrapper(expiresInput())
    await input.setValue('2026-02-31 09:00')
    input.element.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }))
    await settle()
    expect(dialog().textContent).toContain('有效日期')
    expect(titleInput().value).toBe('机房调整')
    expect(contentInput().value).toBe('正文保留。')
    expect(submitButton().disabled).toBe(true)
    await submitForm()
    expect(createMock.create).not.toHaveBeenCalled()
  })

  it('服务端拒绝过期时间时保留草稿、在字段旁说明并聚焦时间字段', async () => {
    createMock.create.mockRejectedValue({
      response: { data: { detail: { code: 'INVALID_EXPIRES_AT', message: '过期时间必须晚于当前时间' } } },
    })
    const wrapper = mountComposer()
    await settle()
    await fillDraft('机房调整', '正文不能丢。')
    const dateField = wrapper.findComponent(TeacherDateTimeField)
    await dateField.vm.$emit('update:modelValue', new Date(Date.now() + 60 * 60 * 1000).toISOString())
    await settle()
    expect(submitButton().disabled).toBe(false)
    await submitForm()
    expect(createMock.create).toHaveBeenCalledTimes(1)
    expect(dialog()).not.toBeNull()
    expect(dialog().textContent).toContain('过期时间必须晚于当前时间')
    expect(titleInput().value).toBe('机房调整')
    expect(contentInput().value).toBe('正文不能丢。')
    expect(document.activeElement).toBe(expiresInput())
    // The stale expiry must be corrected before the teacher can publish again.
    expect(submitButton().disabled).toBe(true)
  })

  it('普通服务器错误保持对话框打开并展示错误，保留草稿', async () => {
    createMock.create.mockRejectedValue({ response: { data: { detail: { message: '发布失败，请稍后重试' } } } })
    const wrapper = mountComposer()
    await settle()
    await fillDraft()
    await submitForm()
    expect(dialog()).not.toBeNull()
    const alert = dialog().querySelector('.composer-error')
    expect(alert).not.toBeNull()
    expect(alert.textContent).toContain('发布失败')
    expect(titleInput().value).toBe('机房调整')
    expect(contentInput().value).toBe('本周实验课调整到 A302。')
    expect(wrapper.emitted('published')).toBeUndefined()
  })

  it('发布中防重入：按钮禁用并显示发布中，重复提交只调用一次，Esc 不关闭', async () => {
    const pending = deferred()
    createMock.create.mockReturnValue(pending.promise)
    const wrapper = mountComposer()
    await settle()
    await fillDraft()
    await submitForm()
    expect(createMock.create).toHaveBeenCalledTimes(1)
    expect(submitButton().disabled).toBe(true)
    expect(submitButton().textContent).toContain('发布中…')
    expect(dialog().getAttribute('aria-busy')).toBe('true')

    form().dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    new DOMWrapper(submitButton()).element.click()
    await settle()
    expect(createMock.create).toHaveBeenCalledTimes(1)

    document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await settle()
    expect(dialog()).not.toBeNull()
    expect(wrapper.emitted('close')).toBeUndefined()

    pending.resolve({ data: { id: 101 } })
    await settle()
    expect(wrapper.emitted('published')).toHaveLength(1)
    expect(submitButton().textContent).toContain('发布公告')
  })

  it('空表单可直接取消；填写草稿后取消需在同一弹窗内确认，继续编辑保留内容，放弃才关闭', async () => {
    const wrapper = mountComposer()
    await settle()
    new DOMWrapper(cancelButton()).element.click()
    await settle()
    expect(wrapper.emitted('close')).toHaveLength(1)

    // Re-open with a fresh composer to exercise the dirty guard.
    wrapper.unmount()
    wrappers.length = 0
    document.body.innerHTML = '<div id="teacher-overlay-root"></div>'
    const second = mountComposer()
    await settle()
    await fillDraft('未发草稿', '这段正文尚未发布。')
    new DOMWrapper(cancelButton()).element.click()
    await settle()
    expect(second.emitted('close')).toBeUndefined()
    expect(dialog().querySelector('.discard-panel')).not.toBeNull()
    expect(dialog().textContent).toContain('公告尚未发布')
    expect(form()).toBeNull()
    expect(dialog().querySelector('.ta-dialog-foot').textContent).toContain('继续编辑')
    expect(dialog().querySelector('.ta-dialog-foot').textContent).toContain('放弃并关闭')

    new DOMWrapper(dialog().querySelector('.ta-dialog-foot .ta-btn-ghost')).element.click()
    await settle()
    expect(form()).not.toBeNull()
    expect(titleInput().value).toBe('未发草稿')
    expect(contentInput().value).toBe('这段正文尚未发布。')
    expect(document.activeElement).toBe(titleInput())

    new DOMWrapper(cancelButton()).element.click()
    await settle()
    new DOMWrapper(dialog().querySelector('.ta-dialog-foot .ta-btn-primary')).element.click()
    await settle()
    expect(second.emitted('close')).toHaveLength(1)
  })

  it('Escape 关闭未填写表单并请求父级关闭', async () => {
    document.getElementById('opener').focus()
    const wrapper = mountComposer()
    await settle()
    expect(document.activeElement).toBe(titleInput())
    document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await settle()
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('Tab 焦点圈由 TeacherDialog 统一托管：最后一个控件 Tab 回到关闭按钮', async () => {
    mountComposer()
    await settle()
    await fillDraft()
    // TeacherDialog uses the same focusable selector; jsdom returns selector
    // groups rather than pure DOM order, so focus its last match explicitly.
    const focusable = [...dialog().querySelectorAll('button:not(:disabled), [href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])')]
      .filter((node) => !node.closest('[inert]'))
    const last = focusable.at(-1)
    last.focus()
    expect(document.activeElement).toBe(last)
    last.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true }))
    await nextTick()
    expect(document.activeElement).toBe(dialog().querySelector('.ta-dialog-close'))
  })
})
