import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import OfferingsView from '../OfferingsView.vue'
import OfferingDetailView from '../OfferingDetailView.vue'

const mocks = vi.hoisted(() => ({
  get: vi.fn(), getOffering: vi.fn(), list: vi.fn(), options: vi.fn(), students: vi.fn(),
  templates: vi.fn(), reviewHistory: vi.fn(), create: vi.fn(), previewStudents: vi.fn(),
  removeStudent: vi.fn(), addStudents: vi.fn(), courseList: vi.fn(), role: 'admin', routeId: 1, routerPush: vi.fn(),
}))
vi.mock('../../../api/client.js', () => ({ default: { get: mocks.get } }))
vi.mock('../../../api/offerings.js', () => ({ offeringsAPI: { ...mocks, get: mocks.getOffering } }))
vi.mock('../../../api/courses.js', () => ({ coursesAPI: { list: mocks.courseList } }))
vi.mock('../../../stores/auth.js', () => ({ useAuthStore: () => ({ get role() { return mocks.role }, get isAdmin() { return mocks.role === 'admin' }, get isTeacher() { return mocks.role === 'teacher' }, get isStudent() { return mocks.role === 'student' }, get user() { return { id: 501, role: mocks.role } } }) }))
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: mocks.routerPush }),
  useRoute: () => ({ params: { id: mocks.routeId } }),
}))
const datasets = {
  '/courses': Array.from({ length: 101 }, (_, i) => ({ id: i + 1, title: `课程${i + 1}` })),
  '/academic-terms': Array.from({ length: 101 }, (_, i) => ({ id: i + 1, name: `学期${i + 1}`, status: 'active' })),
  '/teaching-classes': Array.from({ length: 101 }, (_, i) => ({ id: i + 1, name: `班级${i + 1}`, academic_term_id: 1, status: i === 0 ? 'archived' : 'active' })),
  '/users': Array.from({ length: 101 }, (_, i) => ({ id: i + 1, real_name: `教师${i + 1}`, username: `teacher${i + 1}`, status: 'active' })),
  '/users/students': Array.from({ length: 205 }, (_, i) => ({ id: i + 1, real_name: `学生${i + 1}`, student_no: `S${i + 1}` })),
}
const offerings = [1, 2].map(id => ({ id, course_id: 1, academic_term_id: 1, teaching_class_id: id, teacher_id: 101, teacher_name: '教师101', course_title: '共享课程', class_name: `${id}班`, term_name: '当前学期', status: 'active' }))
const wrappers = []
const getList = async (path, { params }) => {
  const rows = (datasets[path] || []).filter(row => path !== '/teaching-classes' || row.academic_term_id === params.academic_term_id)
  const filtered = rows.filter(row => !params.q || (path === '/users' ? row.real_name === params.q || row.username === params.q : JSON.stringify(row).includes(params.q)))
  return { data: { items: filtered.slice((params.page - 1) * params.page_size, params.page * params.page_size), total: filtered.length } }
}
async function mountView(component) {
  const wrapper = mount(component, { global: { stubs: { AppLayout: { template: '<div><slot /></div>' }, LabAssessmentPanel: true, RouterLink: true, Teleport: true } } })
  wrappers.push(wrapper); await flushPromises(); return wrapper
}
const open = () => mountView(OfferingsView)
const openDetail = () => mountView(OfferingDetailView)
const button = (wrapper, name) => wrapper.findAll('button').find(node => node.text() === name)
async function pick(wrapper, opener, page, option) {
  await wrapper.get(`[aria-label="${opener}"]`).trigger('click'); await flushPromises()
  if (page > 1) { const jump = wrapper.get('[aria-label="跳转页码"]'); await jump.setValue(String(page)); await jump.trigger('keydown.enter'); await flushPromises() }
  await wrapper.findAll('.candidate-row').find(row => row.text() === option).get('input').setValue(true)
  await button(wrapper, '确认选择').trigger('click'); await flushPromises()
}
beforeEach(() => {
  vi.resetAllMocks(); mocks.role = 'admin'; mocks.routeId = 1; mocks.get.mockImplementation(getList)
  mocks.list.mockResolvedValue({ data: { items: offerings, page: 1, page_size: 20, total: offerings.length } })
  mocks.getOffering.mockImplementation(id => Promise.resolve({ data: offerings.find(row => row.id === Number(id)) }))
  mocks.options.mockResolvedValue({ data: { items: offerings } })
  mocks.students.mockResolvedValue({ data: { items: [{ id: 1, real_name: '学生1', student_no: 'S1', status: 'active' }] } })
  mocks.templates.mockResolvedValue({ data: { tasks: [], experiments: [] } })
  mocks.reviewHistory.mockResolvedValue({ data: { items: [], tasks: [], total: 0 } })
  mocks.create.mockResolvedValue({ data: { id: 3 } }); mocks.addStudents.mockResolvedValue({})
  mocks.courseList.mockResolvedValue({ data: { items: [{ id: 101, title: '课程101' }], total: 1 } })
})
afterEach(() => { wrappers.splice(0).forEach(wrapper => wrapper.unmount()); vi.useRealTimers() })

describe('授课安排完整候选', () => {
  it('101条学期完整加载，课程、教师第101条可提交并创建独立教学班，列表按需读取', async () => {
    const wrapper = await open()
    expect(mocks.get.mock.calls.map(([path]) => path)).toEqual(['/academic-terms', '/academic-terms'])
    expect(wrapper.get('form select').findAll('option')).toHaveLength(102)
    await wrapper.get('form select').setValue('1')
    await pick(wrapper, '选择课程', 6, '课程101')
    await wrapper.get('[aria-label="教学班编码"]').setValue(' PYTHON-A ')
    await wrapper.get('[aria-label="教学班名称"]').setValue(' Python A班 ')
    await pick(wrapper, '选择授课教师', 6, '教师101 · teacher101')
    await wrapper.get('form').trigger('submit'); await flushPromises()
    expect(mocks.create).toHaveBeenCalledWith({ course_id: 101, academic_term_id: 1, teacher_id: 101, code: 'PYTHON-A', name: 'Python A班' })
    const courseCalls = mocks.get.mock.calls.filter(([path]) => path === '/courses')
    expect(courseCalls.every(([, { params }]) => params.page_size === 20 && params.sort_by === 'title' && !('academic_term_id' in params))).toBe(true)
    expect(mocks.get.mock.calls.filter(([path]) => path === '/users').every(([, { params }]) => params.role === 'teacher' && params.status_filter === 'active')).toBe(true)
    expect(mocks.get.mock.calls.filter(([path]) => path === '/academic-terms')).toHaveLength(2)
  })

  it('列表只取当前页，分页切换重新请求，管理入口进入独立详情页', async () => {
    const all = Array.from({ length: 25 }, (_, index) => ({ ...offerings[0], id: index + 1, class_name: `${index + 1}班` }))
    mocks.list.mockImplementation(({ page, page_size }) => ({ data: {
      items: all.slice((page - 1) * page_size, page * page_size), page, page_size, total: all.length,
    } }))
    mocks.options.mockResolvedValue({ data: { items: all } })
    const wrapper = await open()
    expect(mocks.list).toHaveBeenCalledWith({ page: 1, page_size: 20 })
    expect(mocks.options).toHaveBeenCalledWith()
    expect(wrapper.findAll('.class-card')).toHaveLength(20)
    await wrapper.get('[aria-label="教学班列表分页"] button[aria-label="下一页"]').trigger('click'); await flushPromises()
    expect(mocks.list).toHaveBeenLastCalledWith({ page: 2, page_size: 20 })
    expect(wrapper.findAll('.class-card')).toHaveLength(5)
    await wrapper.findAll('.class-card')[0].trigger('click')
    expect(mocks.routerPush).toHaveBeenCalledWith('/admin/offerings/21')
    expect(wrapper.find('.workspace-panel').exists()).toBe(false)
  })

  it('待确认按教学班 API 的原状态值查询', async () => {
    const wrapper = await open()
    const pending = { ...offerings[0], id: 3, status: 'pending_assignment', class_name: '待分配班' }
    mocks.list.mockImplementation(({ status }) => {
      const items = [pending].filter(row => row.status === status)
      return { data: { items, total: items.length } }
    })
    const select = wrapper.get('[aria-label="教学班状态"]')
    const option = select.findAll('option').find(node => node.text() === '待确认')
    await select.setValue(option.element.value)
    await flushPromises()
    expect(mocks.list).toHaveBeenLastCalledWith({ page: 1, page_size: 20, status: 'pending_assignment' })
    expect(wrapper.get('.class-card').text()).toContain('待分配班')
  })

  it.each(['resolve', 'reject'])('快速切换教学班状态后不接受迟到的目录、统计或错误：%s', async mode => {
    const wrapper = await open()
    let resolve, reject
    const archived = { ...offerings[1], class_name: '已结束班', status: 'archived' }
    const data = { items: [archived], total: 1 }
    mocks.list.mockReturnValueOnce(new Promise((ok, fail) => { resolve = ok; reject = fail }))
      .mockResolvedValueOnce({ data })
    mocks.options.mockResolvedValueOnce({ data: { items: offerings } }).mockResolvedValueOnce({ data })
    const select = wrapper.get('[aria-label="教学班状态"]')
    await select.setValue('active')
    await select.setValue('archived')
    await flushPromises()
    if (mode === 'resolve') resolve({ data: { items: offerings, total: 2 } })
    else reject(new Error('旧筛选失败'))
    await flushPromises()
    expect(wrapper.find('.feedback-error').exists()).toBe(false)
    expect(wrapper.get('.directory-total').text()).toContain('1 个教学班')
    expect(wrapper.get('.offering-metrics .m-value').text()).toBe('1')
    expect(wrapper.get('.class-card').text()).toContain('已结束班')
    await wrapper.get('.class-card').trigger('click')
    expect(mocks.routerPush).toHaveBeenCalledWith('/admin/offerings/2')
  })

  it('筛选失败不再展示可操作的旧班级，查询可重试；过期请求也不能解除最新请求的忙状态', async () => {
    const wrapper = await open()
    let finishOld, failCurrent
    mocks.list.mockReturnValueOnce(new Promise(resolve => { finishOld = resolve }))
      .mockReturnValueOnce(new Promise((_, reject) => { failCurrent = reject }))
    const select = wrapper.get('[aria-label="教学班状态"]')
    await select.setValue('active')
    await select.setValue('archived')
    finishOld({ data: { items: offerings, total: 2 } })
    await flushPromises()
    expect(wrapper.get('.directory-filters button[type="submit"]').element.disabled).toBe(true)
    failCurrent(new Error('当前筛选失败'))
    await flushPromises()
    expect(wrapper.get('.feedback-error').text()).toContain('当前筛选失败')
    expect(wrapper.findAll('.class-card')).toHaveLength(0)
    expect(wrapper.find('.directory-empty').exists()).toBe(false)
    const items = [{ ...offerings[1], status: 'archived', class_name: '归档课' }]
    mocks.list.mockResolvedValueOnce({ data: { items, total: 1 } })
    await wrapper.get('.directory-filters').trigger('submit')
    await flushPromises()
    expect(wrapper.get('.class-card').text()).toContain('归档课')
    expect(wrapper.find('.feedback-error').exists()).toBe(false)
  })

  it('详情页直接加载当前实例，转班候选来自轻量options全集', async () => {
    const all = Array.from({ length: 25 }, (_, index) => ({ ...offerings[0], id: index + 1, class_name: `${index + 1}班` }))
    mocks.options.mockResolvedValue({ data: { items: all } })
    const wrapper = await openDetail()
    expect(mocks.getOffering).toHaveBeenCalledWith(1)
    expect(mocks.students).toHaveBeenCalledWith(1)
    expect(wrapper.get('h1').text()).toBe('1班')
    const transfer = wrapper.findAll('label').find(label => label.text().includes('转入教学班')).get('select')
    expect(transfer.findAll('option')).toHaveLength(25)
  })

  it('学期第二页失败不发布半份选项，仍可选择课程；重试后去重并完整替换', async () => {
    let fail = true
    mocks.get.mockImplementation(async (path, args) => {
      if (path === '/academic-terms' && args.params.page === 2 && fail) throw new Error('学期暂不可用')
      const result = await getList(path, args)
      if (path === '/academic-terms' && args.params.page === 2) result.data.items.unshift(datasets[path][0])
      return result
    })
    const wrapper = await open()
    expect(wrapper.get('form select').findAll('option')).toHaveLength(1)
    await pick(wrapper, '选择课程', 1, '课程1')
    expect(wrapper.get('[aria-label="选择课程"]').text()).toBe('课程1')
    fail = false; await button(wrapper, '重试学期加载').trigger('click'); await flushPromises()
    expect(wrapper.get('form select').findAll('option')).toHaveLength(102)
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  })

  it('学期切换保留独立教学班名称，不读取旧班级候选', async () => {
    const wrapper = await open()
    await wrapper.get('[aria-label="教学班编码"]').setValue('PYTHON-A')
    await wrapper.get('[aria-label="教学班名称"]').setValue('Python A班')
    await wrapper.get('form select').setValue('2')
    expect(wrapper.get('[aria-label="教学班名称"]').element.value).toBe('Python A班')
    expect(wrapper.find('[aria-label="选择教学班"]').exists()).toBe(false)
    expect(mocks.get.mock.calls.some(([path]) => path === '/teaching-classes')).toBe(false)
    await wrapper.get('form').trigger('submit')
    expect(mocks.create).not.toHaveBeenCalled()
  })

  it('205名学生跨页选择，本班禁选，取消保留确认值', async () => {
    const wrapper = await openDetail()
    await button(wrapper, '授课设置').trigger('click')
    expect(wrapper.get('[aria-label="选择负责教师"]').text()).toBe('教师101')
    await button(wrapper, '学生名单1').trigger('click')
    await wrapper.get('[aria-label="选择补充学生"]').trigger('click'); await flushPromises()
    expect(wrapper.findAll('.candidate-row')[0].get('input').element.disabled).toBe(true)
    await wrapper.findAll('.candidate-row')[1].get('input').setValue(true)
    const jump = wrapper.get('[aria-label="跳转页码"]'); await jump.setValue('11'); await jump.trigger('keydown.enter'); await flushPromises()
    await wrapper.findAll('.candidate-row').find(row => row.text() === 'S205 · 学生205').get('input').setValue(true)
    await button(wrapper, '确认选择').trigger('click'); await flushPromises()
    expect(wrapper.get('.chosen-students').text()).toContain('学生205')
    await wrapper.get('[aria-label="选择补充学生"]').trigger('click'); await flushPromises()
    await wrapper.get('[aria-label="移除S205 · 学生205"]').trigger('click')
    await button(wrapper, '取消').trigger('click')
    expect(wrapper.get('.chosen-students').text()).toContain('学生205')
    expect(mocks.get.mock.calls.filter(([path]) => path === '/users/students').every(([, { params }]) => params.page_size === 20 && params.scope === 'directory' && !('exclude_class_id' in params))).toBe(true)
  })

  it('行政班选人先预览，确认只传预览ID且更换选择使旧预览失效', async () => {
    datasets['/administrative-classes'] = [{ id: 9, name: '二班', code: 'BD24-2', entry_year: 2024, major: { name: '大数据' } }]
    mocks.previewStudents.mockResolvedValue({ data: { preview_id: 'fixed-roster', summary: { selected: 1, add: 1, already_present: 0, conflicts: 0 }, items: [{ student_id: 5, student_no: 'S5', real_name: '学生5', action: 'add' }] } })
    const wrapper = await openDetail()
    await pick(wrapper, '从行政班选择学生', 1, '大数据 · 2024级 · 二班 · BD24-2')
    await button(wrapper, '预览课程名单').trigger('click'); await flushPromises()
    expect(mocks.previewStudents).toHaveBeenCalledWith(1, { administrative_class_ids: [9], student_ids: [] })
    expect(mocks.addStudents).not.toHaveBeenCalled()
    expect(wrapper.get('.roster-preview').text()).toContain('学生5')
    await wrapper.get('input[placeholder="授权、转班或负责人变更原因"]').setValue('本学期授课安排')
    await pick(wrapper, '从行政班选择学生', 1, '大数据 · 2024级 · 二班 · BD24-2')
    expect(wrapper.find('.roster-preview').exists()).toBe(false)
    await button(wrapper, '预览课程名单').trigger('click'); await flushPromises()
    await button(wrapper, '确认加入课程名单').trigger('click'); await flushPromises()
    expect(mocks.addStudents).toHaveBeenCalledWith(1, { preview_id: 'fixed-roster', reason: '本学期授课安排' })
    expect(wrapper.find('.roster-preview').exists()).toBe(false)
  })

  it('移出课程必须填写原因并确认，取消不改变名单', async () => {
    const wrapper = await openDetail()
    await button(wrapper, '移出课程').trigger('click')
    expect(button(wrapper, '确认移出').element.disabled).toBe(true)
    await button(wrapper, '取消').trigger('click')
    expect(mocks.removeStudent).not.toHaveBeenCalled()
    await button(wrapper, '移出课程').trigger('click')
    await wrapper.get('.roster-dialog input').setValue('学生退课')
    mocks.removeStudent.mockResolvedValue({})
    await wrapper.get('.roster-dialog form').trigger('submit'); await flushPromises()
    expect(mocks.removeStudent).toHaveBeenCalledWith(1, 1, '学生退课')
    expect(wrapper.find('.roster-dialog').exists()).toBe(false)
    expect(wrapper.text()).toContain('行政班归属不变')
  })

  it('教师可维护本人教学班名单，补充学生只检索目录且不加载历史核对', async () => {
    mocks.role = 'teacher'
    const wrapper = await openDetail()
    expect(mocks.options).toHaveBeenCalledWith()
    expect(mocks.reviewHistory).not.toHaveBeenCalled()
    expect(wrapper.get('input[placeholder="授权、转班或负责人变更原因"]').exists()).toBe(true)
    expect(wrapper.get('[aria-label="从行政班选择学生"]').exists()).toBe(true)
    expect(button(wrapper, '移出课程')).toBeTruthy()
    expect(button(wrapper, '授课设置')).toBeUndefined()
    expect(button(wrapper, '历史核对')).toBeUndefined()
    await wrapper.get('[aria-label="选择补充学生"]').trigger('click'); await flushPromises()
    const directoryCalls = mocks.get.mock.calls.filter(([path]) => path === '/users/students')
    expect(directoryCalls.length).toBeGreaterThan(0)
    expect(directoryCalls.every(([, { params }]) => params.scope === 'directory')).toBe(true)
  })

  it('关闭学期的教学班只读，不开放选人、预览、移出或任务发布', async () => {
    mocks.getOffering.mockResolvedValue({ data: { ...offerings[0], read_only: true, term_status: 'closed' } })
    const wrapper = await openDetail()
    expect(wrapper.text()).toContain('本教学班当前只读')
    expect(wrapper.get('[aria-label="选择补充学生"]').element.disabled).toBe(true)
    expect(wrapper.get('[aria-label="从行政班选择学生"]').element.disabled).toBe(true)
    expect(button(wrapper, '移出课程').element.disabled).toBe(true)
    expect(button(wrapper, '发布本班实验')).toBeUndefined()
  })

  it('教师搜索提示精确匹配且保留所选教师，局部失败可重试', async () => {
    vi.useFakeTimers()
    const wrapper = await open()
    await wrapper.get('[aria-label="选择授课教师"]').trigger('click'); await flushPromises()
    expect(wrapper.get('[role="dialog"]').text()).toContain('完整姓名或账号精确搜索')
    mocks.get.mockRejectedValueOnce(new Error('offline'))
    await wrapper.get('input[type="search"]').setValue('教师101'); await vi.advanceTimersByTimeAsync(250); await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('重试')
    await button(wrapper, '重试').trigger('click'); await flushPromises()
    expect(mocks.get).toHaveBeenLastCalledWith('/users', { params: { page: 1, page_size: 20, q: '教师101', role: 'teacher', status_filter: 'active' } })
    await wrapper.get('.candidate-row input').setValue(true); await button(wrapper, '确认选择').trigger('click')
    expect(wrapper.get('[aria-label="选择授课教师"]').text()).toContain('教师101')
  })

  it('学生角色不请求候选或学期接口，也不显示新建教学班', async () => {
    mocks.role = 'student'
    const wrapper = await open()
    expect(mocks.get).not.toHaveBeenCalled()
    expect(wrapper.find('[aria-label="选择课程"]').exists()).toBe(false)
    expect(wrapper.findAll('button').some(node => node.text().includes('新建教学班'))).toBe(false)
  })

  it('教师可见新建教学班入口，仅按需加载学期，不请求管理员候选', async () => {
    mocks.role = 'teacher'
    const wrapper = await open()
    expect(wrapper.findAll('button').some(node => node.text().includes('新建教学班'))).toBe(true)
    expect(wrapper.get('[aria-label="选择课程"]').isVisible()).toBe(false)
    expect(mocks.get.mock.calls.length).toBeGreaterThan(0)
    expect(mocks.get.mock.calls.every(([path]) => path === '/academic-terms')).toBe(true)
    expect(wrapper.find('[aria-label="选择授课教师"]').exists()).toBe(false)
  })

  it('教师空态提示为新负责课程开班', async () => {
    mocks.role = 'teacher'
    mocks.list.mockResolvedValue({ data: { items: [], total: 0 } })
    const wrapper = await open()
    expect(wrapper.text()).toContain('点击右上角“新建教学班”为你负责的课程开班。')
  })

  it('教师为本人课程开班：课程来自本人课程接口，提交 teacher_id 为本人且状态 active', async () => {
    mocks.role = 'teacher'
    mocks.list.mockResolvedValue({ data: { items: [], total: 0 } })
    const wrapper = await open()
    await wrapper.findAll('button').find(node => node.text().includes('新建教学班')).trigger('click')
    await flushPromises()
    expect(wrapper.find('[aria-label="选择授课教师"]').exists()).toBe(false)
    await wrapper.get('[aria-label="选择课程"]').trigger('click'); await flushPromises()
    expect(mocks.courseList).toHaveBeenCalledWith(expect.objectContaining({ page: 1, page_size: 20, sort_by: 'title' }))
    expect(mocks.get.mock.calls.some(([path]) => path === '/courses')).toBe(false)
    await wrapper.findAll('.candidate-row').find(row => row.text() === '课程101').get('input').setValue(true)
    await wrapper.findAll('button').find(node => node.text() === '确认选择').trigger('click'); await flushPromises()
    await wrapper.get('.offering-create select').setValue('1')
    await wrapper.get('[aria-label="教学班编码"]').setValue('PY-B')
    await wrapper.get('[aria-label="教学班名称"]').setValue('Python B班')
    await wrapper.get('.offering-create').trigger('submit'); await flushPromises()
    expect(mocks.create).toHaveBeenCalledWith({ course_id: 101, academic_term_id: 1, teacher_id: 501, code: 'PY-B', name: 'Python B班', status: 'active' })
  })
})
