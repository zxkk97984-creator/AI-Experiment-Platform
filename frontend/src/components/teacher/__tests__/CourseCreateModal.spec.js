import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

const showToastMock = vi.hoisted(() => vi.fn())
const authState = vi.hoisted(() => ({ isAdmin: true }))
vi.mock('../../../stores/auth.js', () => ({ useAuthStore: () => authState }))

vi.mock('../../../api/courses', () => ({
  coursesAPI: {
    create: vi.fn(),
    uploadCourseCover: vi.fn(),
    addWhitelistStudent: vi.fn(),
  },
}))

vi.mock('../../../api/users', () => ({
  usersAPI: {
    listStudents: vi.fn(),
  },
}))

vi.mock('../../../stores/app', () => ({
  useAppStore: () => ({ showToast: showToastMock }),
}))

import { coursesAPI } from '../../../api/courses.js'
import { usersAPI } from '../../../api/users.js'
import CourseCreateModal from '../CourseCreateModal.vue'

const terms = [
  { id: 1, name: '2026 秋季学期', status: 'active' },
  { id: 2, name: '2025 春季学期', status: 'closed' },
]

function mountModal(options = {}) {
  return mount(CourseCreateModal, {
    props: { terms },
    attachTo: options.attachTo,
    global: {
      stubs: {
        AppIcon: { template: '<span />' },
        Teleport: { template: '<div><slot /></div>' },
      },
    },
  })
}

function footerButton(wrapper, text) {
  const button = wrapper.findAll('.ta-dialog-foot button').find(item => item.text() === text)
  expect(button, `弹窗底部应有「${text}」`).toBeDefined()
  return button
}

async function finishToChapters(wrapper) {
  await footerButton(wrapper, '维护章节').trigger('click')
  await flushPromises()
}

async function submitAndCreate(wrapper) {
  await wrapper.get('form').trigger('submit')
  await flushPromises()
}

describe('CourseCreateModal', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    authState.isAdmin = true
    coursesAPI.create.mockResolvedValue({ data: { id: 99, title: '数据结构' } })
    coursesAPI.uploadCourseCover.mockResolvedValue({ data: { id: 99, title: '数据结构', cover: 'covers/99.png' } })
    coursesAPI.addWhitelistStudent.mockResolvedValue({})
    usersAPI.listStudents.mockResolvedValue({
      data: { items: [{ id: 7, username: 'student_7', real_name: '李同学', status: 'active' }] },
    })
  })

  it('只有课程名称是提交必填项，可选开课设置默认折叠但仍保留字段，关闭学期不可选', async () => {
    const wrapper = mountModal()
    const submit = wrapper.get('button[type="submit"]')

    expect(submit.attributes('disabled')).toBeDefined()
    expect(wrapper.get('.ta-dialog-head').text()).toContain('创建课程')
    expect(submit.text()).toBe('创建草稿')
    const toggle = wrapper.get('.course-create-optional-toggle')
    expect(toggle.attributes('aria-expanded')).toBe('false')
    expect(wrapper.get('#course-create-optional-fields').isVisible()).toBe(false)
    expect(wrapper.find('[data-testid="course-create-term"]').exists()).toBe(true)
    expect(wrapper.findAll('option[disabled]').map((option) => option.text())).toContain('2025 春季学期（已关闭）')
  })

  it('设置课程字段时不绑定旧教学班，提交创建并选择维护章节', async () => {
    const wrapper = mountModal()

    await wrapper.get('input[placeholder="输入课程名称"]').setValue(' 数据结构 ')
    await wrapper.get('input[placeholder="例如：CS101"]').setValue(' CS101 ')
    await wrapper.get('textarea[placeholder="输入课程简介"]').setValue('数据结构与算法')
    await wrapper.get('[data-testid="course-create-term"]').setValue('1')
    await flushPromises()
    await wrapper.get('input[type="datetime-local"]').setValue('2026-09-01T08:00')
    await wrapper.get('input[type="number"]').setValue('90')
    expect(wrapper.text()).toContain('课程内容不绑定学期教学班')
    expect(wrapper.text()).toContain('课程负责人可在「教学班」中建立独立教学班并导入学生名单')
    await submitAndCreate(wrapper)

    expect(coursesAPI.create).toHaveBeenCalledWith({
      title: '数据结构',
      code: 'CS101',
      description: '数据结构与算法',
      academic_term_id: 1,
      start_time: '2026-09-01T08:00',
      visibility: 'class',
      default_score: 90,
    })
    // 成功草稿先展示真实去向，不直接跳转、不提前 emit created。
    expect(wrapper.emitted('created')).toBeUndefined()
    expect(wrapper.get('.course-create-success').text()).toContain('课程草稿已创建')
    expect(wrapper.findAll('.ta-dialog-foot button').map((button) => button.text())).toEqual(
      expect.arrayContaining(['稍后处理', '创建教学班', '维护章节']),
    )
    expect(wrapper.text()).not.toContain('由管理员在「授课安排」中建立')
    await finishToChapters(wrapper)
    expect(wrapper.emitted('created')).toEqual([[{ id: 99, title: '数据结构' }, 'chapters']])
  })

  it('成功草稿可前往创建教学班，已有班级时给出已有班级去向', async () => {
    coursesAPI.create.mockResolvedValue({
      data: { id: 99, title: '数据结构', can_manage: true, course_offerings: [{ id: 5, class_name: '大数据合班' }] },
    })
    let wrapper = mountModal()
    await wrapper.get('input[placeholder="输入课程名称"]').setValue('数据结构')
    await submitAndCreate(wrapper)
    await footerButton(wrapper, '创建教学班').trigger('click')
    expect(wrapper.emitted('created')).toEqual([[expect.objectContaining({ id: 99 }), 'offering']])

    wrapper = mountModal()
    await wrapper.get('input[placeholder="输入课程名称"]').setValue('数据结构')
    await submitAndCreate(wrapper)
    expect(wrapper.get('.course-create-success-existing').text()).toContain('大数据合班')
    await footerButton(wrapper, '已有班级').trigger('click')
    expect(wrapper.emitted('created')).toEqual([[expect.objectContaining({ id: 99 }), 'existing']])
  })

  it('创建成功切到成功态后焦点落在弹窗内的成功标题，不落到 body', async () => {
    const wrapper = mountModal({ attachTo: document.body })
    try {
      await wrapper.get('input[placeholder="输入课程名称"]').setValue('焦点测试课程')
      await submitAndCreate(wrapper)
      await flushPromises()
      const heading = wrapper.get('.course-create-success h3')
      expect(heading.text()).toBe('课程草稿已创建')
      expect(heading.attributes('tabindex')).toBe('-1')
      expect(heading.element.closest('.ta-dialog')).not.toBeNull()
      expect(document.activeElement).toBe(heading.element)
      expect(document.activeElement).not.toBe(document.body)
    } finally {
      wrapper.unmount()
    }
  })

  it('带未完成步骤点击稍后处理进入成功态后，焦点同样回到成功标题', async () => {
    authState.isAdmin = true
    coursesAPI.addWhitelistStudent.mockRejectedValueOnce(new Error('稍后处理'))
    const wrapper = mountModal({ attachTo: document.body })
    try {
      await wrapper.get('input[placeholder="输入课程名称"]').setValue('稍后处理课程')
      await wrapper.get('[data-testid="course-create-visibility"]').setValue('whitelist')
      await flushPromises()
      await wrapper.get('.wl-add').trigger('click')
      await submitAndCreate(wrapper)
      await footerButton(wrapper, '稍后处理').trigger('click')
      await flushPromises()
      const heading = wrapper.get('.course-create-success h3')
      expect(heading.element.closest('.ta-dialog')).not.toBeNull()
      expect(document.activeElement).toBe(heading.element)
    } finally {
      wrapper.unmount()
    }
  })

  it('非课程负责人不展示创建教学班入口，解释原因并保留维护章节', async () => {
    authState.isAdmin = false
    coursesAPI.create.mockResolvedValue({ data: { id: 99, title: '数据结构', can_manage: false } })
    const wrapper = mountModal()
    await wrapper.get('input[placeholder="输入课程名称"]').setValue('数据结构')
    await submitAndCreate(wrapper)
    expect(wrapper.text()).toContain('当前账号不是该课程负责人，无法创建教学班')
    expect(wrapper.findAll('.ta-dialog-foot button').some((button) => button.text().includes('创建教学班'))).toBe(false)
    await finishToChapters(wrapper)
    expect(wrapper.emitted('created')).toEqual([[expect.objectContaining({ id: 99 }), 'chapters']])
  })

  it('封面上传失败后可重试且不会重复创建课程，成功后仍需选择去向', async () => {
    coursesAPI.uploadCourseCover
      .mockRejectedValueOnce({ response: { data: { detail: { message: '上传失败' } } } })
      .mockResolvedValueOnce({ data: { id: 99, title: '数据结构', cover: 'covers/99.png' } })
    const wrapper = mountModal()
    const file = new File(['cover'], 'cover.png', { type: 'image/png' })

    await wrapper.get('input[placeholder="输入课程名称"]').setValue('数据结构')
    const fileInput = wrapper.get('input[type="file"]').element
    Object.defineProperty(fileInput, 'files', { value: [file], configurable: true })
    await wrapper.get('input[type="file"]').trigger('change')
    await submitAndCreate(wrapper)

    expect(wrapper.get('[role="status"]').text()).toContain('封面上传失败')
    await footerButton(wrapper, '重试上传').trigger('click')
    await flushPromises()

    expect(coursesAPI.create).toHaveBeenCalledTimes(1)
    expect(coursesAPI.uploadCourseCover).toHaveBeenCalledTimes(2)
    expect(wrapper.emitted('created')).toBeUndefined()
    await finishToChapters(wrapper)
    expect(wrapper.emitted('created')).toEqual([[expect.objectContaining({ id: 99 }), 'chapters']])
  })

  it('创建前可选择学生白名单，创建成功后再写入课程白名单', async () => {
    const wrapper = mountModal()

    await wrapper.get('input[placeholder="输入课程名称"]').setValue('数据结构')
    await wrapper.get('[data-testid="course-create-visibility"]').setValue('whitelist')
    await flushPromises()
    await wrapper.get('.wl-add').trigger('click')
    await submitAndCreate(wrapper)

    expect(coursesAPI.create).toHaveBeenCalledTimes(1)
    expect(coursesAPI.addWhitelistStudent).toHaveBeenCalledWith(99, 7)
    expect(wrapper.emitted('created')).toBeUndefined()
    await finishToChapters(wrapper)
    expect(wrapper.emitted('created')).toEqual([[expect.objectContaining({ id: 99 }), 'chapters']])
  })

  it('未填写内容按 Esc 关闭弹窗，标题为空时不会提交', async () => {
    const wrapper = mountModal()

    await wrapper.get('form').trigger('submit')
    expect(coursesAPI.create).not.toHaveBeenCalled()

    await wrapper.get('.ta-dialog').trigger('keydown', { key: 'Escape' })
    await flushPromises()
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('已填写内容时 Esc / 遮罩 / 关闭按钮先触发脏守卫，不直接丢弃草稿', async () => {
    const wrapper = mountModal()
    await wrapper.get('input[placeholder="输入课程名称"]').setValue('未保存课程')

    await wrapper.get('.ta-dialog').trigger('keydown', { key: 'Escape' })
    expect(wrapper.emitted('close')).toBeUndefined()
    expect(wrapper.get('[role="alertdialog"]').text()).toContain('放弃未保存的修改')
    expect(wrapper.get('input[placeholder="输入课程名称"]').element.value).toBe('未保存课程')

    await wrapper.findAll('button').find((button) => button.text() === '继续编辑').trigger('click')
    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(false)

    await wrapper.get('.ta-dialog-backdrop').trigger('mousedown')
    expect(wrapper.emitted('close')).toBeUndefined()
    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(true)

    await wrapper.get('.ta-dialog').trigger('keydown', { key: 'Escape' })
    await flushPromises()
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('教师新建课程时先保留指定学生范围，不再提示必须找管理员安排教学班', async () => {
    authState.isAdmin = false
    const wrapper = mountModal()
    await wrapper.get('input[placeholder="输入课程名称"]').setValue('教师新课')
    await wrapper.get('[data-testid="course-create-visibility"]').setValue('whitelist')
    await flushPromises()
    expect(wrapper.find('.wl-add').exists()).toBe(false)
    expect(wrapper.text()).toContain('课程设置')
    expect(wrapper.text()).toContain('课程负责人创建教学班')
    expect(wrapper.text()).not.toContain('待管理员安排')
    expect(usersAPI.listStudents).not.toHaveBeenCalled()
    await submitAndCreate(wrapper)
    expect(coursesAPI.create).toHaveBeenCalledWith(expect.objectContaining({ visibility: 'whitelist' }))
    expect(coursesAPI.addWhitelistStudent).not.toHaveBeenCalled()
    expect(wrapper.get('.course-create-success').text()).toContain('课程负责人可以自行创建教学班')
    wrapper.unmount()
  })

  it.each([['0', 0], ['', 100]])('默认评分为“%s”时按 %s 创建，避免零分变成满分', async (value, expected) => {
    const wrapper = mountModal()
    await wrapper.get('input[placeholder="输入课程名称"]').setValue('默认评分')
    await wrapper.get('input[type="number"]').setValue(value)
    await submitAndCreate(wrapper)
    expect(coursesAPI.create).toHaveBeenCalledWith(expect.objectContaining({ default_score: expected }))
    wrapper.unmount()
  })

  it('并发触发表单提交只发起一次创建', async () => {
    const wrapper = mountModal()
    await wrapper.get('input[placeholder="输入课程名称"]').setValue('只创建一次')
    await Promise.all([wrapper.get('form').trigger('submit'), wrapper.get('form').trigger('submit')])
    await flushPromises()
    expect(coursesAPI.create).toHaveBeenCalledTimes(1)
    await finishToChapters(wrapper)
    expect(wrapper.emitted('created')).toHaveLength(1)
    wrapper.unmount()
  })

  it('封面失败后更换文件仍可上传至原课程，不丢失重试入口或重建草稿', async () => {
    coursesAPI.uploadCourseCover.mockRejectedValueOnce(new Error('断网'))
    const wrapper = mountModal()
    const title = wrapper.get('input[placeholder="输入课程名称"]')
    await title.setValue('课程封面')
    const input = wrapper.get('input[type="file"]')
    async function select(name) {
      const file = new File(['cover'], name, { type: 'image/png' })
      Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
      await input.trigger('change')
      return file
    }
    await select('first.png')
    await submitAndCreate(wrapper)
    const second = await select('second.png')
    expect(wrapper.get('input[placeholder="输入课程名称"]').element.disabled).toBe(true)
    expect(wrapper.text()).toContain('重试上传')
    await wrapper.get('form').trigger('submit')
    await footerButton(wrapper, '重试上传').trigger('click')
    await flushPromises()
    expect(coursesAPI.create).toHaveBeenCalledTimes(1)
    expect(coursesAPI.uploadCourseCover).toHaveBeenLastCalledWith(99, second, expect.anything())
    await finishToChapters(wrapper)
    expect(wrapper.emitted('created')).toHaveLength(1)
    wrapper.unmount()
  })

  it('名单首次回包丢失，重试时只认精确重复码，不跳过其他冲突，也不重建课程', async () => {
    const conflict = code => ({ response: { status: 409, data: { detail: { code, message: '请求冲突' } } } })
    coursesAPI.addWhitelistStudent.mockRejectedValueOnce(new Error('回包丢失'))
      .mockRejectedValueOnce(conflict('ACADEMIC_TERM_CLOSED'))
      .mockRejectedValueOnce(conflict('WHITELIST_ENTRY_EXISTS'))
    const wrapper = mountModal()
    await wrapper.get('input[placeholder="输入课程名称"]').setValue('已确认学生')
    await wrapper.get('[data-testid="course-create-visibility"]').setValue('whitelist')
    await flushPromises()
    await wrapper.get('.wl-add').trigger('click')
    await submitAndCreate(wrapper)
    for (let i = 0; i < 2; i++) {
      expect(wrapper.emitted('created')).toBeUndefined()
      await footerButton(wrapper, '重试保存').trigger('click')
      await flushPromises()
    }
    expect(coursesAPI.create).toHaveBeenCalledTimes(1)
    expect(coursesAPI.addWhitelistStudent).toHaveBeenCalledTimes(3)
    await finishToChapters(wrapper)
    expect(wrapper.emitted('created')).toHaveLength(1)
    wrapper.unmount()
  })

  it('创建后因名单待处理返回列表也应刷新，不能假装已回滚；稍后处理仍可进入去向', async () => {
    coursesAPI.addWhitelistStudent.mockRejectedValueOnce(new Error('稍后处理'))
    const wrapper = mountModal()
    await wrapper.get('input[placeholder="输入课程名称"]').setValue('新草稿')
    await wrapper.get('[data-testid="course-create-visibility"]').setValue('whitelist')
    await flushPromises()
    await wrapper.get('.wl-add').trigger('click')
    await submitAndCreate(wrapper)
    await footerButton(wrapper, '稍后处理').trigger('click')
    await flushPromises()
    expect(wrapper.find('.course-create-success').exists()).toBe(true)
    expect(wrapper.get('.course-create-success').text()).toContain('已跳过未完成步骤')
    expect(wrapper.emitted('created')).toBeUndefined()
    await footerButton(wrapper, '维护章节').trigger('click')
    expect(wrapper.emitted('created')).toEqual([[expect.objectContaining({ id: 99 }), 'chapters']])
    expect(coursesAPI.create).toHaveBeenCalledTimes(1)

    const second = mountModal()
    coursesAPI.addWhitelistStudent.mockRejectedValueOnce(new Error('稍后处理'))
    await second.get('input[placeholder="输入课程名称"]').setValue('新草稿')
    await second.get('[data-testid="course-create-visibility"]').setValue('whitelist')
    await flushPromises()
    await second.get('.wl-add').trigger('click')
    await submitAndCreate(second)
    await footerButton(second, '返回列表').trigger('click')
    expect(second.emitted('created')).toEqual([[expect.objectContaining({ id: 99 }), 'dismiss']])
    expect(coursesAPI.create).toHaveBeenCalledTimes(2)
    second.unmount()
  })
})
