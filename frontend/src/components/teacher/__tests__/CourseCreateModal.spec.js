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

function mountModal() {
  return mount(CourseCreateModal, {
    props: { terms },
    global: {
      stubs: {
        AppIcon: { template: '<span />' },
        Teleport: { template: '<div><slot /></div>' },
      },
    },
  })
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

  it('只有课程名称是提交必填项，关闭学期不可选', async () => {
    const wrapper = mountModal()
    const submit = wrapper.get('button[type="submit"]')

    expect(submit.attributes('disabled')).toBeDefined()
    expect(wrapper.findAll('option[disabled]').map((option) => option.text())).toContain('2025 春季学期（已关闭）')
  })

  it('设置课程字段时不绑定旧教学班', async () => {
    const wrapper = mountModal()
    const selects = wrapper.findAll('select')

    await wrapper.get('input[placeholder="输入课程名称"]').setValue(' 数据结构 ')
    await wrapper.get('input[placeholder="例如：CS101"]').setValue(' CS101 ')
    await wrapper.get('textarea[placeholder="输入课程简介"]').setValue('数据结构与算法')
    await selects[0].setValue('1')
    await flushPromises()
    await wrapper.get('input[type="datetime-local"]').setValue('2026-09-01T08:00')
    await wrapper.get('input[type="number"]').setValue('90')
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(wrapper.text()).toContain('由管理员在「授课安排」中建立独立教学班')
    expect(coursesAPI.create).toHaveBeenCalledWith({
      title: '数据结构',
      code: 'CS101',
      description: '数据结构与算法',
      academic_term_id: 1,
      start_time: '2026-09-01T08:00',
      visibility: 'class',
      default_score: 90,
    })
    expect(wrapper.emitted('created')).toHaveLength(1)
  })

  it('封面上传失败后可重试且不会重复创建课程', async () => {
    coursesAPI.uploadCourseCover
      .mockRejectedValueOnce({ response: { data: { detail: { message: '上传失败' } } } })
      .mockResolvedValueOnce({ data: { id: 99, title: '数据结构', cover: 'covers/99.png' } })
    const wrapper = mountModal()
    const file = new File(['cover'], 'cover.png', { type: 'image/png' })

    await wrapper.get('input[placeholder="输入课程名称"]').setValue('数据结构')
    const fileInput = wrapper.get('input[type="file"]').element
    Object.defineProperty(fileInput, 'files', { value: [file], configurable: true })
    await wrapper.get('input[type="file"]').trigger('change')
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(wrapper.get('[role="status"]').text()).toContain('封面上传失败')
    await wrapper.findAll('button').find((button) => button.text() === '重试上传').trigger('click')
    await flushPromises()

    expect(coursesAPI.create).toHaveBeenCalledTimes(1)
    expect(coursesAPI.uploadCourseCover).toHaveBeenCalledTimes(2)
    expect(wrapper.emitted('created')).toHaveLength(1)
  })

  it('创建前可选择学生白名单，创建成功后再写入课程白名单', async () => {
    const wrapper = mountModal()

    await wrapper.get('input[placeholder="输入课程名称"]').setValue('数据结构')
    await wrapper.get('[data-testid="course-create-visibility"]').setValue('whitelist')
    await flushPromises()
    await wrapper.get('.wl-add').trigger('click')
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(coursesAPI.create).toHaveBeenCalledTimes(1)
    expect(coursesAPI.addWhitelistStudent).toHaveBeenCalledWith(99, 7)
    expect(wrapper.emitted('created')).toHaveLength(1)
  })

  it('按 Esc 关闭弹窗，标题为空时不会提交', async () => {
    const wrapper = mountModal()

    await wrapper.get('form').trigger('submit')
    expect(coursesAPI.create).not.toHaveBeenCalled()

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await flushPromises()
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('教师新建课程时先保留指定学生范围，等待本课程授课安排后再配置名单', async () => {
    authState.isAdmin = false
    const wrapper = mountModal()
    await wrapper.get('input[placeholder="输入课程名称"]').setValue('教师新课')
    await wrapper.get('[data-testid="course-create-visibility"]').setValue('whitelist')
    await flushPromises()
    expect(wrapper.find('.wl-add').exists()).toBe(false)
    expect(wrapper.text()).toContain('课程设置')
    expect(usersAPI.listStudents).not.toHaveBeenCalled()
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(coursesAPI.create).toHaveBeenCalledWith(expect.objectContaining({ visibility: 'whitelist' }))
    expect(coursesAPI.addWhitelistStudent).not.toHaveBeenCalled()
    expect(wrapper.emitted('created')).toHaveLength(1)
    wrapper.unmount()
  })

  it.each([['0', 0], ['', 100]])('默认评分为“%s”时按 %s 创建，避免零分变成满分', async (value, expected) => {
    const wrapper = mountModal()
    await wrapper.get('input[placeholder="输入课程名称"]').setValue('默认评分')
    await wrapper.get('input[type="number"]').setValue(value)
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(coursesAPI.create).toHaveBeenCalledWith(expect.objectContaining({ default_score: expected }))
    wrapper.unmount()
  })

  it('并发触发表单提交只发起一次创建', async () => {
    const wrapper = mountModal()
    await wrapper.get('input[placeholder="输入课程名称"]').setValue('只创建一次')
    await Promise.all([wrapper.get('form').trigger('submit'), wrapper.get('form').trigger('submit')])
    await flushPromises()
    expect(coursesAPI.create).toHaveBeenCalledTimes(1)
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
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    const second = await select('second.png')
    expect(title.element.disabled).toBe(true)
    expect(wrapper.text()).toContain('重试上传')
    await wrapper.get('form').trigger('submit')
    await wrapper.findAll('button').find(button => button.text() === '重试上传').trigger('click')
    await flushPromises()
    expect(coursesAPI.create).toHaveBeenCalledTimes(1)
    expect(coursesAPI.uploadCourseCover).toHaveBeenLastCalledWith(99, second, expect.anything())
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
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    for (let i = 0; i < 2; i++) {
      expect(wrapper.emitted('created')).toBeUndefined()
      await wrapper.findAll('button').find(button => button.text() === '重试保存').trigger('click')
      await flushPromises()
    }
    expect(coursesAPI.create).toHaveBeenCalledTimes(1)
    expect(coursesAPI.addWhitelistStudent).toHaveBeenCalledTimes(3)
    expect(wrapper.emitted('created')).toHaveLength(1)
    wrapper.unmount()
  })

  it('创建后因名单待处理返回列表也应刷新，不能假装已回滚', async () => {
    coursesAPI.addWhitelistStudent.mockRejectedValueOnce(new Error('稍后处理'))
    const wrapper = mountModal()
    await wrapper.get('input[placeholder="输入课程名称"]').setValue('新草稿')
    await wrapper.get('[data-testid="course-create-visibility"]').setValue('whitelist')
    await flushPromises()
    await wrapper.get('.wl-add').trigger('click')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    await wrapper.findAll('button').find(button => button.text() === '返回列表').trigger('click')
    expect(wrapper.emitted('created')).toEqual([[]])
    expect(coursesAPI.create).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })
})
