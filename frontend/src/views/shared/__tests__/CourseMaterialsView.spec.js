import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import CourseMaterialsView from '../CourseMaterialsView.vue'

const state = vi.hoisted(() => ({ role: 'student', route: { params: {}, query: {} }, push: vi.fn() }))
vi.mock('vue-router', () => ({ useRoute: () => state.route, useRouter: () => ({ push: state.push }) }))
vi.mock('../../../stores/auth.js', () => ({ useAuthStore: () => state }))
vi.mock('../../../api/courses.js', () => ({ coursesAPI: { list: vi.fn(), get: vi.fn(), getChapters: vi.fn() } }))
vi.mock('../../../api/courseMaterials.js', () => ({ courseMaterialsAPI: {
  list: vi.fn(), chapters: vi.fn(), offerings: vi.fn(), activities: vi.fn(), activityOptions: vi.fn(),
  access: vi.fn(), create: vi.fn(), update: vi.fn(), upload: vi.fn(), archive: vi.fn(), link: vi.fn(), unlink: vi.fn(),
} }))
import { coursesAPI } from '../../../api/courses.js'
import { courseMaterialsAPI as api } from '../../../api/courseMaterials.js'
const pdf = { id: 4, title: '第一章讲义', description: '课程参考资料', chapter_id: 2, category: 'lecture', status: 'published',
  filename: '讲义.pdf', content_type: 'application/pdf', size_bytes: 1024, previewable: true, source: 'file', version: 3 }
async function render(props = {}) {
  const wrapper = mount(CourseMaterialsView, { props, global: { stubs: { AppLayout: { template: '<div><slot /></div>' } } } })
  await flushPromises(); return wrapper
}

describe('course material page', () => {
  beforeEach(() => {
    vi.clearAllMocks(); state.role = 'student'; state.route = { params: {}, query: {} }
    coursesAPI.list.mockResolvedValue({ data: { items: [{ id: 1, title: '人工智能基础' }] } })
    api.chapters.mockResolvedValue({ data: { items: [{ id: 2, title: '第一章' }] } })
    api.list.mockResolvedValue({ data: { items: [pdf], can_edit: false, total: 1 } })
    api.offerings.mockResolvedValue({ data: { items: [{ id: 9, course_id: 1, class_name: '一班', term_name: '秋季', status: 'active' }] } })
    api.activities.mockResolvedValue({ data: [{ id: 8, title: '本班练习', chapter_id: 2, status: 'published', route: '/student/assignments/5?offering_id=9' }] })
    api.activityOptions.mockResolvedValue({ data: [] })
  })
  it('shows chapter materials and authorized activities without edit controls', async () => {
    const wrapper = await render()
    expect(wrapper.text()).toContain('第一章讲义'); expect(wrapper.text()).toContain('本班练习')
    expect(wrapper.text()).not.toContain('添加资料'); expect(wrapper.text()).not.toContain('关联本班学习活动')
    await wrapper.find('.activities button').trigger('click')
    expect(state.push).toHaveBeenCalledWith('/student/assignments/5?offering_id=9')
  })
  it('嵌入课程时固定课程，不渲染跨课程选择器或整页外壳', async () => {
    const wrapper = await render({ embedded: true, courseId: '1', offeringId: '9' })
    expect(coursesAPI.list).not.toHaveBeenCalled()
    expect(wrapper.findComponent({ name: 'AppLayout' }).exists()).toBe(false)
    expect(wrapper.findAll('.filters select')).toHaveLength(2)
    expect(wrapper.get('h2').text()).toBe('课程资料')
    expect(api.list).toHaveBeenCalledWith('1', expect.objectContaining({ offering_id: '9' }))
    expect(wrapper.text()).toContain('第一章讲义')
  })
  it('错误班级上下文不回退到其他班级读取资料', async () => {
    const wrapper = await render({ embedded: true, courseId: '1', offeringId: '999' })
    expect(wrapper.get('[role="alert"]').text()).toContain('指定班级不属于当前课程')
    expect(api.list).not.toHaveBeenCalled()
    expect(api.activities).not.toHaveBeenCalled()
  })
  it('切换课程后旧资料请求的迟到响应被忽略', async () => {
    let resolveOld
    api.list.mockReturnValueOnce(new Promise(resolve => { resolveOld = resolve }))
    const wrapper = await render({ embedded: true, courseId: '1' })
    api.offerings.mockResolvedValue({ data: { items: [] } })
    api.list.mockResolvedValue({ data: { items: [{ ...pdf, title: '新课程资料' }], total: 1, can_edit: false } })
    await wrapper.setProps({ courseId: '2' }); await flushPromises()
    resolveOld({ data: { items: [{ ...pdf, title: '旧课程迟到资料' }], total: 1, can_edit: false } }); await flushPromises()
    expect(wrapper.text()).toContain('新课程资料')
    expect(wrapper.text()).not.toContain('旧课程迟到资料')
  })
  it('restores an explicitly requested course beyond the first 100 courses', async () => {
    state.role = 'admin'; state.route.query = { course_id: '101', offering_id: '109' }
    coursesAPI.list.mockResolvedValue({ data: { items: Array.from({ length: 100 }, (_, i) => ({ id: i + 1, title: `课程${i + 1}` })) } })
    coursesAPI.get.mockResolvedValue({ data: { id: 101, title: '第101门课程' } })
    api.offerings.mockResolvedValue({ data: { items: [{ id: 109, course_id: 101, class_name: '返回班级', term_name: '秋季', status: 'active' }] } })
    const wrapper = await render()
    expect(wrapper.find('.filters select').element.value).toBe('101')
    expect(wrapper.findAll('.filters select')[1].element.value).toBe('109')
    expect(wrapper.text()).toContain('第101门课程')
    expect(coursesAPI.get).toHaveBeenCalledWith('101')
    expect(api.list).toHaveBeenCalledWith('101', expect.objectContaining({ offering_id: '109' }))
  })
  it.each([403, 404])('keeps an inaccessible requested course explicit (%s), without selecting the first course', async (status) => {
    state.route.query = { course_id: '101', offering_id: '109' }
    coursesAPI.get.mockRejectedValue({ response: { status, data: { detail: { message: '指定课程不可访问' } } } })
    const wrapper = await render()
    expect(wrapper.find('[role="alert"]').text()).toContain('指定课程不可访问')
    expect(wrapper.find('.filters select').element.value).toBe('')
    expect(api.list).not.toHaveBeenCalled()
  })
  it('retries the requested course lookup instead of silently loading the first course', async () => {
    state.route.query = { course_id: '101', offering_id: '109' }
    api.offerings.mockResolvedValue({ data: { items: [{ id: 109, course_id: 101, class_name: '返回班级', term_name: '秋季', status: 'active' }] } })
    coursesAPI.get.mockRejectedValueOnce({ response: { data: { detail: { message: '课程服务暂不可用' } } } })
    const wrapper = await render()
    coursesAPI.get.mockResolvedValue({ data: { id: 101, title: '恢复的课程' } })
    await wrapper.find('.state button').trigger('click'); await flushPromises()
    expect(wrapper.find('.filters select').element.value).toBe('101')
    expect(api.list).toHaveBeenCalledWith('101', expect.objectContaining({ offering_id: '109' }))
  })
  it('uses the admin activity editor URL with its material return context', async () => {
    state.role = 'admin'
    const route = '/admin/assignments/5/edit?offering_id=9&from=materials&course_id=1'
    api.activities.mockResolvedValue({ data: [{ id: 8, title: '本班练习', chapter_id: 2, status: 'published', route }] })
    const wrapper = await render()
    await wrapper.find('.activities button').trigger('click')
    expect(state.push).toHaveBeenCalledWith(route)
  })
  it('requests offering-bound PDF preview and closes it', async () => {
    api.access.mockResolvedValue({ data: { url: '/api/v1/media/course-materials/4?sig=test', previewable: true } })
    const wrapper = await render()
    await wrapper.findAll('.actions button').find(button => button.text() === '预览').trigger('click'); await flushPromises()
    expect(api.access).toHaveBeenCalledWith(4, { offering_id: '9', preview: true })
    expect(wrapper.find('iframe').attributes('title')).toBe('第一章讲义 PDF 预览')
    await wrapper.find('.preview-modal button').trigger('click')
    expect(wrapper.find('iframe').exists()).toBe(false)
  })
  it('downloads a file using the selected course offering', async () => {
    api.access.mockResolvedValue({ data: { url: '/api/v1/media/course-materials/4?sig=test', previewable: false } })
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    try {
      const wrapper = await render({ embedded: true, courseId: '1', offeringId: '9' })
      await wrapper.findAll('.actions button').find(button => button.text() === '下载').trigger('click')
      await flushPromises()
      expect(api.access).toHaveBeenCalledWith(4, { offering_id: '9', preview: false })
      expect(click).toHaveBeenCalledTimes(1)
    } finally { click.mockRestore() }
  })
  it('ignores a delayed preview after changing course', async () => {
    let resolveAccess
    api.access.mockReturnValueOnce(new Promise(resolve => { resolveAccess = resolve }))
    const wrapper = await render({ embedded: true, courseId: '1', offeringId: '9' })
    await wrapper.findAll('.actions button').find(button => button.text() === '预览').trigger('click')
    api.offerings.mockResolvedValue({ data: { items: [] } })
    await wrapper.setProps({ courseId: '2', offeringId: '' }); await flushPromises()
    resolveAccess({ data: { url: '/api/v1/media/course-materials/4?sig=test', previewable: true } })
    await flushPromises()
    expect(wrapper.find('iframe').exists()).toBe(false)
  })
  it('opens official URL in browser with noopener without fetching access URL', async () => {
    api.list.mockResolvedValue({ data: { items: [{ ...pdf, source: 'external', external_url: 'https://www.python.org/downloads/' }], can_edit: false, total: 1 } })
    const wrapper = await render(), anchor = wrapper.find('.actions a')
    expect(anchor.attributes('href')).toBe('https://www.python.org/downloads/')
    expect(anchor.attributes('rel')).toBe('noopener noreferrer'); expect(anchor.attributes('target')).toBe('_blank')
    expect(api.access).not.toHaveBeenCalled()
  })
  it('assigned teacher reads shared content and selects only offered activity options', async () => {
    state.role = 'teacher'
    api.activityOptions.mockResolvedValue({ data: [{ target_type: 'assignment', target_id: 20, title: '本班作业', status: 'published' }] })
    const wrapper = await render()
    expect(wrapper.text()).toContain('共享资料由课程负责人维护')
    expect(wrapper.text()).toContain('方便学生在课程资料中找到')
    expect(wrapper.text()).toContain('关联不会创建或发布活动；移除关联也不会删除原活动')
    expect(wrapper.text()).not.toContain('添加资料'); expect(wrapper.find('.link-form').text()).toContain('本班作业')
    api.link.mockResolvedValue({ data: {} })
    await wrapper.findAll('.link-form select')[0].setValue('2'); await wrapper.findAll('.link-form select')[2].setValue('20')
    await wrapper.find('.link-form').trigger('submit'); await flushPromises()
    expect(api.link).toHaveBeenCalledWith('9', { chapter_id: 2, target_type: 'assignment', target_id: 20 })
  })
  it('owner creates draft metadata, uploads file and publishes after success', async () => {
    state.role = 'teacher'; api.list.mockResolvedValue({ data: { items: [pdf], can_edit: true, total: 1 } })
    api.create.mockResolvedValue({ data: { ...pdf, id: 12, version: 1, status: 'draft' } })
    api.upload.mockResolvedValue({ data: { ...pdf, id: 12, version: 2, status: 'draft' } })
    api.update.mockResolvedValue({ data: { ...pdf, id: 12, version: 3 } })
    const wrapper = await render()
    await wrapper.find('.add-material-btn').trigger('click')
    const editor = wrapper.findComponent({ name: 'MaterialEditor' })
    const file = new File(['%PDF-1.7'], 'new.pdf', { type: 'application/pdf' })
    editor.vm.$emit('save', { title: '新讲义', description: '', chapter_id: 2, category: 'lecture', source: 'file', external_url: '', order_index: 0, status: 'published', file })
    await flushPromises()
    expect(api.upload.mock.calls[0].slice(0, 3)).toEqual([12, file, 1])
    expect(api.update).toHaveBeenCalledWith(12, { version: 2, status: 'published' })
    expect(wrapper.findComponent({ name: 'MaterialEditor' }).exists()).toBe(false)
  })
  it('preserves explicit unavailable and empty states', async () => {
    api.list.mockRejectedValue({ response: { data: { detail: { message: '无权访问课程资料' } } } })
    const wrapper = await render()
    expect(wrapper.find('[role="alert"]').text()).toContain('无权访问课程资料')
    api.list.mockResolvedValue({ data: { items: [], total: 0, can_edit: false } }); api.activities.mockResolvedValue({ data: [] })
    await wrapper.find('.state button').trigger('click'); await flushPromises()
    expect(wrapper.text()).toContain('本章节暂无资料或活动')
  })
  it('uses configured list response limits in the editor before any metadata write', async () => {
    state.role = 'teacher'
    api.list.mockResolvedValue({ data: { items: [pdf], can_edit: true, total: 1,
      ordinary_max_bytes: 3 * 1048576, large_max_bytes: 7 * 1048576 } })
    const wrapper = await render()
    await wrapper.find('.add-material-btn').trigger('click')
    expect(wrapper.find('[role="dialog"]').text()).toContain('IPYNB 最大 3 MiB')
    expect(wrapper.find('[role="dialog"]').text()).toContain('视频、ZIP 最大 7 MiB')
    await wrapper.find('[role="dialog"] input[maxlength="200"]').setValue('讲义')
    const input = wrapper.find('input[type="file"]'), oversized = new File(['x'], 'lecture.pdf')
    Object.defineProperty(oversized, 'size', { value: 3 * 1048576 + 1 })
    Object.defineProperty(input.element, 'files', { value: [oversized] })
    await input.trigger('change')
    await wrapper.find('[role="dialog"] form').trigger('submit')
    expect(wrapper.find('[role="dialog"] [role="alert"]').text()).toContain('超过 3 MiB')
    expect(api.create).not.toHaveBeenCalled()
    expect(api.upload).not.toHaveBeenCalled()
  })

  describe('分步上传与发布失败后的重试', () => {
    const draft = { ...pdf, id: 12, title: '新讲义', status: 'draft', chapter_id: null, filename: null,
      description: null, order_index: 0, version: 1 }
    const uploaded = { ...draft, filename: 'new.pdf', version: 2 }
    const file = new File(['PDF'], 'new.pdf', { type: 'application/pdf' })

    async function openEditor() {
      state.role = 'teacher'
      api.list.mockResolvedValue({ data: { items: [], can_edit: true, total: 0, ordinary_max_bytes: 1024, large_max_bytes: 2048 } })
      api.create.mockReset().mockResolvedValue({ data: draft })
      api.upload.mockReset().mockResolvedValue({ data: uploaded })
      api.update.mockReset().mockResolvedValue({ data: { ...uploaded, status: 'published', version: 3 } })
      const view = await render({ embedded: true, courseId: '1', offeringId: '9' })
      await view.get('.add-material-btn').trigger('click')
      await view.get('[role="dialog"] input[maxlength="200"]').setValue('新讲义')
      const input = view.get('input[type="file"]')
      Object.defineProperty(input.element, 'files', { value: [file] })
      await input.trigger('change')
      await view.findAll('[role="dialog"] select').at(-1).setValue('published')
      return view
    }
    async function save(view) {
      await view.get('[role="dialog"] form').trigger('submit')
      await flushPromises()
    }

    it.each([undefined, 408, 503])('新建回执不明时保留表单，核对前不能重发 (%s)', async status => {
      const view = await openEditor()
      api.create.mockRejectedValueOnce(status ? { response: { status } } : new Error('offline'))
      await save(view)
      const dialog = view.get('[role="dialog"]')
      expect(dialog.get('[role="alert"]').text()).toContain('可能已创建草稿')
      expect(dialog.get('a[target="_blank"]').attributes('href')).toBe('/teacher/courses/1/manage?tab=materials&offering_id=9')
      expect(dialog.get('button[type="submit"]').element.disabled).toBe(true)
      await save(view)
      expect(api.create).toHaveBeenCalledTimes(1)
      expect(api.upload).not.toHaveBeenCalled()
      expect(dialog.get('input[maxlength="200"]').element.value).toBe('新讲义')
      expect(dialog.findAll('select').at(-1).element.value).toBe('published')
      await dialog.get('.check-create button').trigger('click')
      expect(api.create).toHaveBeenCalledTimes(1)
      await save(view)
      expect(api.create).toHaveBeenCalledTimes(2)
      expect(api.upload.mock.calls[0].slice(0, 3)).toEqual([12, file, 1])
      expect(view.find('[role="dialog"]').exists()).toBe(false)
    })

    it('明确拒绝的新建可直接修正后重试', async () => {
      const view = await openEditor()
      api.create.mockRejectedValueOnce({ response: { status: 422, data: { detail: { message: '标题无效' } } } })
      await save(view)
      expect(view.get('[role="dialog"] [role="alert"]').text()).toContain('标题无效')
      expect(view.find('.check-create').exists()).toBe(false)
      await save(view)
      expect(api.create).toHaveBeenCalledTimes(2)
      expect(api.upload).toHaveBeenCalledTimes(1)
    })

    it('上传失败后原文件仍可重试，不重复建草稿或改版本，沿用发布选择', async () => {
      const view = await openEditor()
      api.upload.mockRejectedValueOnce(new Error('offline'))
      await save(view)
      expect(view.get('[role="dialog"] [role="alert"]').exists()).toBe(true)
      expect(view.findAll('[role="dialog"] select').at(-1).element.value).toBe('published')
      await save(view)
      expect(api.create).toHaveBeenCalledTimes(1)
      expect(api.upload.mock.calls.map(args => args.slice(0, 3))).toEqual([[12, file, 1], [12, file, 1]])
      expect(api.update.mock.calls).toEqual([[12, { version: 2, status: 'published' }]])
      expect(view.find('[role="dialog"]').exists()).toBe(false)
    })

    it('上传成功但发布失败时仅用最新版本重试发布，不再上传同一文件', async () => {
      const view = await openEditor()
      api.update.mockRejectedValueOnce(new Error('offline'))
      await save(view)
      expect(view.get('[role="dialog"]').text()).toContain('new.pdf')
      await save(view)
      expect(api.create).toHaveBeenCalledTimes(1)
      expect(api.upload).toHaveBeenCalledTimes(1)
      expect(api.update.mock.calls).toEqual(Array(2).fill([12, { version: 2, status: 'published' }]))
      expect(view.find('[role="dialog"]').exists()).toBe(false)
    })

    it('重试前仍能编辑标题，下一步上传使用最新元数据版本', async () => {
      const view = await openEditor()
      api.upload.mockRejectedValueOnce({ code: 'ERR_CANCELED' })
      await save(view)
      await view.get('[role="dialog"] input[maxlength="200"]').setValue('另一份讲义')
      api.update.mockResolvedValueOnce({ data: { ...draft, title: '另一份讲义', version: 2 } })
      api.upload.mockResolvedValueOnce({ data: { ...uploaded, title: '另一份讲义', version: 3 } })
      await save(view)
      expect(api.update.mock.calls[0][1]).toMatchObject({ title: '另一份讲义', version: 1 })
      expect(api.upload.mock.calls.at(-1).slice(0, 3)).toEqual([12, file, 2])
      expect(api.update.mock.calls.at(-1)[1]).toEqual({ version: 3, status: 'published' })
    })

    it('中途放弃重试，重新获取已落库的草稿', async () => {
      const view = await openEditor()
      api.upload.mockRejectedValueOnce(new Error('offline'))
      await save(view)
      api.list.mockResolvedValueOnce({ data: { items: [draft], total: 1, can_edit: true } })
      await view.get('.material-editor .modal-foot button[type="button"]').trigger('click')
      await flushPromises()
      expect(view.find('[role="dialog"]').exists()).toBe(false)
      expect(view.text()).toContain('新讲义')
      expect(api.update).not.toHaveBeenCalled()
    })

    it('请求仍在进行时不重复创建，离开本页后不继续发起上传或发布', async () => {
      const view = await openEditor()
      let finish
      api.create.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
      const editor = view.getComponent({ name: 'MaterialEditor' })
      await view.get('[role="dialog"] form').trigger('submit')
      editor.vm.$emit('save', { ...draft, status: 'published', file })
      expect(api.create).toHaveBeenCalledTimes(1)
      view.unmount()
      finish({ data: draft })
      await flushPromises()
      expect(api.upload).not.toHaveBeenCalled()
      expect(api.update).not.toHaveBeenCalled()
    })

    it('选择上传文件后切换到链接再切回，不暗中提交已不可见的文件', async () => {
      const view = await openEditor()
      const source = view.findAll('[role="dialog"] select')[2]
      await source.setValue('external')
      await source.setValue('file')
      await save(view)
      expect(api.create).not.toHaveBeenCalled()
      expect(api.upload).not.toHaveBeenCalled()
      expect(view.get('[role="dialog"] [role="alert"]').text()).toContain('文件')
    })
  })

  it('移除末页最后一份资料后自动回到最后一个有效页', async () => {
    state.role = 'teacher'
    const first = { data: { total: 51, can_edit: true, items: [{ ...pdf, title: '第一页讲义' }] } }
    const last = { data: { total: 51, can_edit: true, items: [pdf] } }
    api.list.mockResolvedValueOnce(first).mockResolvedValueOnce(last)
      .mockResolvedValueOnce({ data: { total: 50, can_edit: true, items: [] } })
      .mockResolvedValueOnce({ data: { ...first.data, total: 50 } })
    api.archive.mockResolvedValueOnce({})
    const view = await render({ embedded: true, courseId: '1', offeringId: '9' })
    await view.findAll('.pagination button').at(-1).trigger('click')
    await flushPromises()
    await view.findAll('.actions button').find(button => button.text() === '移除').trigger('click')
    await view.get('.confirm-modal .btn-danger-solid').trigger('click')
    await flushPromises()
    expect(api.archive).toHaveBeenCalledWith(pdf.id, pdf.version)
    expect(api.list.mock.calls.map(([, params]) => params.page)).toEqual([1, 2, 2, 1])
    expect(view.get('.material-copy').text()).toContain('第一页讲义')
    expect(view.find('.pagination').exists()).toBe(false)
  })

  describe('A01 教师视图：共享资料与本班活动分范围、空章节单行', () => {
    it('课程共享资料与班级活动分别标注范围，关联活动按钮展开表单', async () => {
      state.role = 'teacher'
      const view = await render({ embedded: true, courseId: '1', offeringId: '9' })
      expect(view.find('.materials-a01').exists()).toBe(true)
      expect(view.get('.materials-class-meta').text()).toContain('一班')
      expect(view.get('.materials-class-meta').text()).toContain('秋季')
      expect(view.get('.materials-class-meta').text()).toContain('教学中')
      expect(view.findAll('.materials-columns span').map(item => item.text())).toEqual(['内容', '类型', '对谁可见', '操作'])
      expect(view.get('.material-row .scope-cell').text()).toContain('课程共享')
      expect(view.get('.material-row .scope-cell').text()).toContain('整门课程')
      expect(view.get('.activity-row .scope-cell').text()).toContain('本班活动')
      expect(view.get('.activity-row .scope-cell').text()).toContain('一班')
      expect(view.get('.material-row .material-type').text()).toBe('讲义')
      expect(view.get('.activity-row .material-type').text()).toBe('班级活动')
      // 关联活动面板由页头按钮展开，默认不占满页面；表单本身仍在。
      expect(view.get('.link-form').element.style.display).toBe('none')
      await view.get('.materials-embedded-actions .link-panel-toggle').trigger('click')
      expect(view.get('.link-panel').classes()).toContain('is-open')
      expect(view.get('.link-form').element.style.display).not.toBe('none')
    })

    it('空章节折叠为单行，有内容章节展示资料并可收起展开', async () => {
      state.role = 'teacher'
      api.chapters.mockResolvedValue({ data: { items: [
        { id: 2, title: '第一章' }, { id: 3, title: '第二章' }, { id: 4, title: '第三章' },
      ] } })
      api.list.mockResolvedValue({ data: { items: [{ ...pdf, chapter_id: 3, title: '第二章讲义' }], can_edit: false, total: 1 } })
      api.activities.mockResolvedValue({ data: [] })
      const view = await render({ embedded: true, courseId: '1', offeringId: '9' })
      const groups = view.findAll('.materials-group')
      expect(groups).toHaveLength(4)
      const emptyGroup = view.findAll('.materials-group.is-empty')
      // 课程公共资料、第一章与第三章均为空 → 单行，不渲染大块空态。
      expect(emptyGroup).toHaveLength(3)
      const emptyChapter = emptyGroup.find(group => group.text().includes('第三章'))
      expect(emptyChapter.get('.materials-empty-title').text()).toContain('第三章')
      expect(emptyChapter.text()).toContain('本章节暂无资料或活动')
      expect(emptyChapter.find('.material-list').exists()).toBe(false)
      expect(emptyChapter.find('.materials-group-head.is-empty-row').exists()).toBe(true)
      const contentGroups = view.findAll('.materials-group:not(.is-empty)')
      expect(contentGroups).toHaveLength(1)
      const contentGroup = contentGroups[0]
      expect(contentGroup.text()).toContain('第二章')
      expect(contentGroup.get('.material-copy').text()).toContain('第二章讲义')
      const toggle = contentGroup.get('.materials-group-toggle')
      expect(toggle.attributes('aria-expanded')).toBe('true')
      await toggle.trigger('click')
      expect(toggle.attributes('aria-expanded')).toBe('false')
      expect(contentGroup.get('.materials-group-body').element.style.display).toBe('none')
      await toggle.trigger('click')
      expect(contentGroup.get('.materials-group-body').element.style.display).not.toBe('none')
    })

    it('新增资料继承当前选中章节，行内添加到本章也使用对应章节', async () => {
      state.role = 'teacher'
      api.list.mockResolvedValue({ data: { items: [pdf], can_edit: true, total: 1 } })
      api.chapters.mockResolvedValue({ data: { items: [{ id: 2, title: '第一章' }, { id: 3, title: '第二章' }] } })
      const view = await render({ embedded: true, courseId: '1', offeringId: '9' })
      await view.get('select[aria-label="章节筛选"]').setValue('2')
      await flushPromises()
      await view.get('.add-material-btn').trigger('click')
      let editor = view.findComponent({ name: 'MaterialEditor' })
      expect(editor.exists()).toBe(true)
      expect(editor.props('material')).toMatchObject({ chapter_id: 2 })
      await view.get('.material-editor .modal-foot button[type="button"]').trigger('click')
      await flushPromises()

      // 全部章节视图下，从「第二章」行直接添加，仍继承该章节。
      await view.get('select[aria-label="章节筛选"]').setValue('')
      await flushPromises()
      const secondGroup = view.findAll('.materials-group').find(group => group.text().includes('第二章'))
      await secondGroup.get('.group-add').trigger('click')
      await flushPromises()
      editor = view.findComponent({ name: 'MaterialEditor' })
      expect(editor.props('material')).toMatchObject({ chapter_id: 3 })
    })

    it('移除关联先说明不会删除源任务，确认后才解除关联并刷新', async () => {
      state.role = 'teacher'
      api.unlink.mockResolvedValue({ data: {} })
      const view = await render({ embedded: true, courseId: '1', offeringId: '9' })
      await view.get('button[aria-label="移除 本班练习 的关联"]').trigger('click')
      expect(api.unlink).not.toHaveBeenCalled()
      const confirm = view.get('.confirm-panel')
      expect(confirm.text()).toContain('移除活动关联')
      expect(confirm.text()).toContain('本班练习')
      expect(confirm.text()).toContain('不会删除原作业、考试或实验任务')
      expect(confirm.text()).toContain('也不影响其他班级')
      await confirm.get('.btn-danger-solid').trigger('click')
      await flushPromises()
      expect(api.unlink).toHaveBeenCalledWith(8)
      expect(api.list).toHaveBeenCalledTimes(2)
    })

    it.each(['teacher', 'student', 'admin'])('%s：类型按全部匹配资料查询，切换时回第一页并保留章节与本班活动', async role => {
      state.role = role
      const rows = [...Array.from({ length: 50 }, (_, i) => ({ ...pdf, id: i + 100, title: `实验讲义 ${i}` })),
        { ...pdf, id: 200, title: '实验演示', category: 'video' }]
      api.list.mockImplementation(async (_, { page, page_size: size, category }) => {
        const matching = rows.filter(row => !category || row.category === category)
        return { data: { items: matching.slice((page - 1) * size, page * size), total: matching.length } }
      })
      const view = await render({ embedded: true, courseId: '1', offeringId: '9' })
      await view.get('select[aria-label="章节筛选"]').setValue('2'); await flushPromises()
      await view.get('input[type="search"]').setValue('实验')
      await view.get('form.search').trigger('submit'); await flushPromises()
      expect(view.text()).not.toContain('实验演示')
      const type = view.get('select[aria-label="资料类型"]')
      await type.setValue('video'); await flushPromises()
      expect(view.text()).toContain('实验演示')
      expect(view.text()).not.toContain('实验讲义')
      expect(view.text()).toContain('本班练习')
      expect(view.get('.group-count').text()).toBe('1 份资料 · 1 项活动')
      expect(view.find('.pagination').exists()).toBe(false)
      expect(api.list).toHaveBeenLastCalledWith('1', expect.objectContaining({
        category: 'video', page: 1, chapter_id: '2', offering_id: '9', q: '实验',
      }))
      await type.setValue('all'); await flushPromises()
      await view.get('.pagination button:last-child').trigger('click'); await flushPromises()
      expect(view.get('.pagination').text()).toContain('第 2 页')
      api.activities.mockResolvedValue({ data: [] })
      await type.setValue('notebook'); await flushPromises()
      expect(api.list).toHaveBeenLastCalledWith('1', expect.objectContaining({ category: 'notebook', page: 1 }))
      expect(view.text()).toContain('当前类型下暂无资料')
      expect(view.find('.pagination').exists()).toBe(false)
    })
  })

  describe('Workspace 视图（学生 S06 / 管理员 AD31）', () => {
    it('学生区分课程共享资料与本班活动，拒绝跨角色活动路由且无编辑控件', async () => {
      state.role = 'student'
      api.activities.mockResolvedValue({ data: [
        { id: 8, title: '本班练习', chapter_id: 2, status: 'published', route: '/student/assignments/5?offering_id=9' },
        { id: 9, title: '越权教师入口', chapter_id: 2, status: 'published', route: '/teacher/assignments/5/edit' },
      ] })
      const view = await render({ embedded: true, courseId: '1', offeringId: '9' })
      expect(view.find('.materials-ws.is-student').exists()).toBe(true)
      expect(view.get('.material-row .scope-cell').text()).toContain('课程共享')
      expect(view.get('.activity-row .scope-cell').text()).toContain('本班活动')
      expect(view.find('.add-material-btn').exists()).toBe(false)
      expect(view.find('.link-panel-toggle').exists()).toBe(false)
      const activityButtons = view.findAll('.activities .activity-title')
      await activityButtons[1].trigger('click')
      expect(state.push).not.toHaveBeenCalled()
      await activityButtons[0].trigger('click')
      expect(state.push).toHaveBeenCalledWith('/student/assignments/5?offering_id=9')
    })

    it('管理员使用 Workspace 视图，移除活动关联前需经确认', async () => {
      state.role = 'admin'
      state.route = { path: '/admin/courses/1/manage', params: {}, query: { tab: 'materials', offering_id: '9' } }
      api.list.mockResolvedValue({ data: { items: [pdf], can_edit: true, total: 1 } })
      api.activities.mockResolvedValue({ data: [{ id: 8, title: '本班练习', chapter_id: 2, status: 'published', route: '/admin/assignments/5/edit' }] })
      api.unlink.mockResolvedValue({ data: {} })
      const view = await render({ embedded: true, courseId: '1', offeringId: '9' })
      expect(view.find('.materials-ws.is-admin').exists()).toBe(true)
      expect(view.get('.add-material-btn').text()).toContain('上传资料')
      await view.get('button[aria-label="移除 本班练习 的关联"]').trigger('click')
      expect(api.unlink).not.toHaveBeenCalled()
      await view.get('.confirm-panel .btn-danger-solid').trigger('click')
      await flushPromises()
      expect(api.unlink).toHaveBeenCalledWith(8)
    })
  })
})
