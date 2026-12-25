import { beforeEach, describe, expect, it, vi } from 'vitest'
import { reactive } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

const nav = vi.hoisted(() => ({ route: null, replace: vi.fn() }))
vi.mock('vue-router', async original => ({ ...await original(), useRoute: () => nav.route, useRouter: () => nav }))
const toast = vi.hoisted(() => vi.fn())
const api = vi.hoisted(() => ({ list: vi.fn(), students: vi.fn() }))
const users = vi.hoisted(() => ({ create: vi.fn(), resetPassword: vi.fn() }))
const admin = vi.hoisted(() => ({ listClasses: vi.fn(), listMajors: vi.fn(), createClass: vi.fn() }))
vi.mock('../../../api/offerings.js', () => ({ offeringsAPI: api }))
vi.mock('../../../api/users.js', () => ({ usersAPI: users }))
vi.mock('../../../api/administrative.js', () => ({ administrativeAPI: admin }))
vi.mock('../../../stores/app.js', () => ({ useAppStore: () => ({ showToast: toast }) }))

import { resetTeacherContext, useTeacherContext } from '../../../stores/teacherContext.js'
import ClassRosterView from '../ClassRosterView.vue'

const offerings = [
  { id: 11, course_title: 'Python 程序设计', class_name: 'Python A班', code: 'PY-A', term_name: '2026 秋季', student_count: 2, status: 'active' },
  { id: 12, course_title: '数据库原理', class_name: '数据库 B班', code: 'DB-B', term_name: '2026 秋季', student_count: 1, status: 'active' },
]
const students = [
  { id: 1, real_name: '甲同学', student_no: '20240001', status: 'active' },
  { id: 2, real_name: '乙同学', student_no: '20240002', status: 'active' },
]
const RouterLinkStub = { props: ['to'], template: '<a :href="to"><slot /></a>' }

let activePinia = null
function mountPage() {
  return mount(ClassRosterView, {
    global: {
      plugins: activePinia ? [activePinia] : [],
      stubs: { AppLayout: { template: '<div><slot /></div>' }, AppIcon: true, CredentialExportPanel: { template: '<div class="credential-panel-stub" />' }, RouterLink: RouterLinkStub, Teleport: true },
    },
  })
}
function buttonByText(wrapper, text) {
  return wrapper.findAll('button').find(node => node.text() === text)
}
function labelWith(wrapper, text) {
  return wrapper.findAll('label').find(label => label.text().includes(text) && label.find('select').exists())
}
const createDialog = wrapper => wrapper.get('.roster-dialog--create')
const classDialog = wrapper => wrapper.get('.roster-dialog--class')
const resetDialog = wrapper => wrapper.get('.ta-dialog')

describe('教师课程教学班名单', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    activePinia = createPinia()
    setActivePinia(activePinia)
    resetTeacherContext()
    nav.route = reactive({ query: {} })
    api.list.mockResolvedValue({ data: { items: offerings } })
    api.students.mockImplementation(id => Promise.resolve({ data: { items: Number(id) === 11 ? students : [students[0]] } }))
    users.create.mockResolvedValue({ data: { id: 99, real_name: '丙同学', student_no: '20240003' } })
    users.resetPassword.mockResolvedValue({ data: { id: 1 } })
    admin.listClasses.mockResolvedValue({ data: { items: [{ id: 5, code: 'CS-01', name: '计科1班', entry_year: 2026, major: { name: '计算机科学' }, status: 'active' }] } })
    admin.listMajors.mockResolvedValue({ data: { items: [{ id: 1, code: 'CS', name: '计算机科学', status: 'active' }] } })
    admin.createClass.mockResolvedValue({ data: { id: 9, code: 'CS-02', name: '计科2班', entry_year: 2026, major_id: 1, major: { id: 1, name: '计算机科学' }, status: 'active', student_count: 0 } })
  })

  it('全局检索打开教师名下后续页的班级，按同名学生的精确 ID 定位', async () => {
    const rows = Array.from({ length: 101 }, (_, i) => ({ ...offerings[0], id: 100 + i, code: 'PY-' + i }))
    const names = Array.from({ length: 23 }, (_, i) => ({ ...students[0], id: i + 1, student_no: 'NO-' + i }))
    api.list.mockResolvedValueOnce({ data: { items: rows.slice(0, 100), total: 101 } })
      .mockResolvedValueOnce({ data: { items: rows.slice(100), total: 101 } })
    api.students.mockResolvedValueOnce({ data: { items: names } })
    nav.route.query = { offering_id: '200', student_id: '22', tab: 'search' }
    const wrapper = mountPage(); await flushPromises()
    // A focused search shows one learner; the class count covers every active member.
    expect(wrapper.get('.roster-summary').text()).toContain('23')
    expect(wrapper.get('.class-row.active .class-meta').text()).toContain('23 人')
    expect(api.students.mock.calls).toEqual([[200]])
    expect(wrapper.get('.class-row.active').text()).toContain('PY-100')
    expect(wrapper.findAll('tbody tr')).toHaveLength(1)
    expect(wrapper.get('tbody').text()).toContain('NO-21')
    expect(wrapper.get('a[href="/teacher/offerings/200"]').exists()).toBe(true)
    await buttonByText(wrapper, '显示全班').trigger('click')
    expect(wrapper.findAll('tbody tr')).toHaveLength(20)
    expect(nav.replace).toHaveBeenCalledWith({ query: { tab: 'search' } })
    expect(users.create).not.toHaveBeenCalled()
    expect(users.resetPassword).not.toHaveBeenCalled()
  })

  it('同页再搜索时以新命中为准，迟到的上次名单不能替换当前学生', async () => {
    let resolveFirst
    api.students.mockImplementationOnce(() => new Promise(resolve => { resolveFirst = resolve }))
    nav.route.query = { offering_id: '12', student_id: '1' }
    const wrapper = mountPage(); await flushPromises()
    nav.route.query = { offering_id: '11', student_id: '2' }
    await flushPromises()
    expect(api.students.mock.calls).toEqual([[12], [11]])
    resolveFirst({ data: { items: [students[0]] } })
    await flushPromises()
    expect(wrapper.get('tbody').text()).toContain('乙同学')
    expect(wrapper.findAll('tbody tr')).toHaveLength(1)
    await wrapper.get('input[type=search]').setValue('甲同学')
    expect(wrapper.get('tbody').text()).toContain('甲同学')
    expect(nav.replace).toHaveBeenCalledWith({ query: {} })
  })

  it('从普通名单页进入搜索时，即使默认班还在加载也能及时切换', async () => {
    let resolveFirst
    api.students.mockImplementationOnce(() => new Promise(resolve => { resolveFirst = resolve }))
    const wrapper = mountPage(); await flushPromises()
    nav.route.query = { offering_id: '12', student_id: '1' }
    await flushPromises()
    expect(api.students.mock.calls).toEqual([[11], [12]])
    resolveFirst({ data: { items: students } })
    await flushPromises()
    expect(wrapper.findAll('tbody tr')).toHaveLength(1)
    expect(wrapper.get('.class-row.active').text()).toContain('DB-B')
  })

  it('过期链接不自动展示第一个班级或错误的学生；手动切班可以恢复', async () => {
    nav.route.query = { offering_id: '77', student_id: '1' }
    const wrapper = mountPage(); await flushPromises()
    expect(api.students).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('未找到对应的教学班')
    expect(wrapper.find('.roster-head-actions').exists()).toBe(false)
    nav.route.query = { offering_id: '11', student_id: '201' }
    await flushPromises()
    expect(wrapper.text()).toContain('在本班未找到该学员')
    expect(wrapper.find('tbody').exists()).toBe(false)
    await wrapper.findAll('.class-row')[1].trigger('click')
    await flushPromises()
    expect(wrapper.get('tbody').text()).toContain('甲同学')
    expect(nav.replace).toHaveBeenCalledWith({ query: {} })
  })

  it('只读取教师自己的课程教学班与独立授课名单，A01 标题与班级上下文', async () => {
    const wrapper = mountPage(); await flushPromises()
    expect(api.list).toHaveBeenCalledWith({ page: 1, page_size: 100 })
    expect(api.students).toHaveBeenCalledWith(11)
    expect(wrapper.get('h1').text()).toBe('班级与学员')
    expect(wrapper.get('.ta-page-sub').text()).toContain('Python 程序设计')
    expect(wrapper.get('.ta-page-sub').text()).toContain('PY-A')
    expect(wrapper.text()).toContain('Python 程序设计 · Python A班')
    expect(wrapper.text()).toContain('2026 秋季 · PY-A · 2 人')
    expect(wrapper.findAll('tbody tr')).toHaveLength(2)
    await wrapper.findAll('.class-row')[1].trigger('click'); await flushPromises()
    expect(api.students).toHaveBeenLastCalledWith(12)
    expect(wrapper.text()).toContain('数据库原理 · 数据库 B班')
  })

  it('搜索与状态筛选在当前授课名单内完成，不请求其他班级或旧教学班', async () => {
    api.students.mockResolvedValueOnce({ data: { items: [...students, { id: 3, real_name: '丙同学', student_no: '20240003', status: 'removed' }] } })
    const wrapper = mountPage(); await flushPromises()
    await wrapper.get('input[placeholder="搜索姓名、学号或账号"]').setValue('20240002')
    await wrapper.get('input[placeholder="搜索姓名、学号或账号"]').trigger('keyup.enter')
    expect(wrapper.findAll('tbody tr')).toHaveLength(1)
    expect(wrapper.text()).toContain('乙同学')
    expect(api.students).toHaveBeenCalledTimes(1)
    await wrapper.get('input[placeholder="搜索姓名、学号或账号"]').setValue('')
    await wrapper.get('[aria-label="名单状态筛选"]').setValue('removed')
    expect(wrapper.findAll('tbody tr')).toHaveLength(1)
    expect(wrapper.get('tbody').text()).toContain('丙同学')
    expect(api.students).toHaveBeenCalledTimes(1)
  })

  it('在名单第二页输入搜索词时立即返回第一页，不出现无分页器的空表', async () => {
    const items = Array.from({ length: 21 }, (_, i) => ({ id: i + 1, real_name: '同学' + i, status: 'active' }))
    api.students.mockResolvedValueOnce({ data: { items } })
    const wrapper = mountPage(); await flushPromises()
    await wrapper.get('nav[aria-label="授课名单分页"] button[aria-label="下一页"]').trigger('click')
    expect(wrapper.get('tbody').text()).toContain('同学20')
    await wrapper.get('input[type="search"]').setValue('同学0')
    expect(wrapper.findAll('tbody tr')).toHaveLength(1)
    expect(wrapper.get('tbody').text()).toContain('同学0')
    expect(api.students).toHaveBeenCalledTimes(1)
  })

  it('教学班翻页时管理链接和名单跟随当前页首项，不保留隐藏班级的操作', async () => {
    const items = Array.from({ length: 21 }, (_, i) => ({ ...offerings[0], id: 11 + i, code: 'PY-' + i }))
    api.list.mockResolvedValueOnce({ data: { items } })
    const wrapper = mountPage(); await flushPromises()
    await wrapper.get('input[type="search"]').setValue('乙同学')
    await wrapper.get('nav[aria-label="课程教学班列表分页"] button[aria-label="下一页"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('.class-row.active').text()).toContain('PY-20')
    expect(wrapper.find('a[href="/teacher/offerings/31"]').exists()).toBe(true)
    expect(wrapper.get('input[type="search"]').element.value).toBe('')
    expect(api.students).toHaveBeenLastCalledWith(31)
    expect(wrapper.get('tbody').text()).toContain('甲同学')
  })

  it('切换 A → B → A → B 后，第一次 B 的迟到响应不会覆盖再次打开的 B', async () => {
    const wrapper = mountPage(); await flushPromises()
    let resolveFirst
    api.students.mockImplementationOnce(() => new Promise(resolve => { resolveFirst = resolve }))
    const [a, b] = wrapper.findAll('.class-row')
    await b.trigger('click')
    await a.trigger('click')
    await b.trigger('click')
    await flushPromises()
    expect(wrapper.get('tbody').text()).toContain('甲同学')
    resolveFirst({ data: { items: [students[1]] } })
    await flushPromises()
    expect(wrapper.get('tbody').text()).toContain('甲同学')
    expect(wrapper.get('tbody').text()).not.toContain('乙同学')
  })

  it('加载名单失败时不误报班级为空，重试只读取当前教学班', async () => {
    api.students.mockRejectedValueOnce(new Error('offline'))
    const wrapper = mountPage(); await flushPromises()
    expect(wrapper.text()).not.toContain('暂无学员')
    await buttonByText(wrapper, '重新加载名单').trigger('click')
    await flushPromises()
    expect(api.students).toHaveBeenLastCalledWith(11)
    expect(wrapper.get('tbody').text()).toContain('乙同学')
    expect(api.list).toHaveBeenCalledTimes(1)
  })

  it('教学班列表请求失败不会引导教师联系管理员分班，重试恢复首班', async () => {
    api.list.mockRejectedValueOnce(new Error('offline'))
    const wrapper = mountPage(); await flushPromises()
    expect(wrapper.text()).not.toContain('暂无课程教学班')
    expect(wrapper.text()).not.toContain('暂无学员')
    await buttonByText(wrapper, '重新加载教学班').trigger('click')
    await flushPromises()
    expect(wrapper.get('.class-row.active').text()).toContain('PY-A')
    expect(wrapper.get('tbody').text()).toContain('甲同学')
  })

  it('提供课程名单管理与逐行重置、凭据入口', async () => {
    const wrapper = mountPage(); await flushPromises()
    expect(wrapper.get('a[href="/teacher/offerings/11"]').text()).toBe('管理课程名单')
    expect(wrapper.findAll('tbody tr')[0].text()).toContain('重置密码')
    expect(wrapper.findAll('tbody tr')[0].text()).toContain('下载凭据')
    expect(buttonByText(wrapper, '补录学生')).toBeTruthy()
  })

  it('补录学生并加入本班：必选行政班，提交学号姓名院系行政班与原因后刷新并展示凭据', async () => {
    const wrapper = mountPage(); await flushPromises()
    await buttonByText(wrapper, '补录学生').trigger('click'); await flushPromises()
    expect(admin.listClasses).toHaveBeenCalledWith({ status: 'active', page: 1, page_size: 100 })
    expect(wrapper.get('.ta-dialog').text()).toContain('补录学生并加入本班')
    await createDialog(wrapper).get('input[placeholder="学生登录账号，须全校唯一"]').setValue(' 20240003 ')
    await createDialog(wrapper).get('input[placeholder="如：本学期补录学生"]').setValue(' 本学期补录 ')
    const inputs = createDialog(wrapper).findAll('.roster-form input')
    await inputs[1].setValue(' 丙同学 ')
    await inputs[2].setValue(' 计算机学院 ')
    const submit = buttonByText(wrapper, '创建并加入本班')
    expect(submit.element.disabled).toBe(true)
    await labelWith(createDialog(wrapper), '行政班').get('select').setValue('5')
    expect(buttonByText(wrapper, '创建并加入本班').element.disabled).toBe(false)
    api.students.mockResolvedValueOnce({ data: { items: [
      ...students,
      { id: 99, real_name: '丙同学', student_no: '20240003', status: 'active' },
      { id: 100, real_name: '丁同学', student_no: '20240004', status: 'transferred' },
    ] } })
    await createDialog(wrapper).get('form').trigger('submit'); await flushPromises()
    expect(users.create).toHaveBeenCalledWith({ student_no: '20240003', real_name: '丙同学', role: 'student', administrative_class_id: 5, offering_id: 11, reason: '本学期补录', department: '计算机学院' })
    expect(api.students).toHaveBeenCalledTimes(2)
    expect(wrapper.get('.roster-summary').text()).toContain('3')
    expect(wrapper.get('.class-row.active .class-meta').text()).toContain('3 人')
    expect(wrapper.findAll('.class-row .class-meta')[1].text()).toContain('1 人')
    expect(wrapper.findAll('.ta-dialog').some(dialog => dialog.text().includes('学生临时凭据'))).toBe(true)
    expect(wrapper.find('.credential-panel-stub').exists()).toBe(true)
    expect(toast).toHaveBeenCalled()
  })

  it('行政班与专业能选择第二页候选，跨页失败时不暴露半份名单且可原地重试', async () => {
    const pages = (name) => {
      let fail = true
      return async ({ page, page_size, status }) => {
        if (page === 2 && fail) {
          fail = false
          throw new Error('第二页中断')
        }
        const all = Array.from({ length: 101 }, (_, i) => ({ id: i + 1, name: name + (i + 1), code: 'C' + (i + 1), status }))
        return { data: { items: all.slice((page - 1) * page_size, page * page_size), total: all.length, page_size } }
      }
    }
    admin.listClasses.mockImplementation(pages('行政班'))
    admin.listMajors.mockImplementation(pages('专业'))
    const wrapper = mountPage(); await flushPromises()
    await buttonByText(wrapper, '补录学生').trigger('click'); await flushPromises()
    await createDialog(wrapper).get('input[placeholder="学生登录账号，须全校唯一"]').setValue('20260101')
    let select = labelWith(createDialog(wrapper), '行政班').get('select')
    expect(select.findAll('option')).toHaveLength(1)
    await buttonByText(createDialog(wrapper), '重试加载行政班').trigger('click'); await flushPromises()
    select = labelWith(createDialog(wrapper), '行政班').get('select')
    expect(select.findAll('option')).toHaveLength(102)
    expect(select.text()).toContain('行政班101')
    expect(createDialog(wrapper).get('input[placeholder="学生登录账号，须全校唯一"]').element.value).toBe('20260101')
    await buttonByText(createDialog(wrapper), '新建行政班').trigger('click'); await flushPromises()
    let major = labelWith(classDialog(wrapper), '专业').get('select')
    expect(major.findAll('option')).toHaveLength(1)
    await buttonByText(classDialog(wrapper), '重试加载专业').trigger('click'); await flushPromises()
    major = labelWith(classDialog(wrapper), '专业').get('select')
    expect(major.findAll('option')).toHaveLength(102)
    await major.setValue('101')
    expect(labelWith(classDialog(wrapper), '专业').get('select').element.value).toBe('101')
    for (const list of [admin.listClasses, admin.listMajors]) {
      expect(list.mock.calls.map(([p]) => p.page)).toEqual([1, 2, 1, 2])
      expect(list.mock.calls.every(([p]) => p.status === 'active' && p.page_size === 100)).toBe(true)
    }
  })

  it('目录未取齐前不能创建新班；不完整的最后一页不能被当成全部候选', async () => {
    let finish
    admin.listClasses.mockResolvedValueOnce({ data: { items: [{ id: 1, name: '旧候选' }], total: 2, page_size: 1 } })
      .mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    const wrapper = mountPage(); await flushPromises()
    await buttonByText(wrapper, '补录学生').trigger('click'); await flushPromises()
    expect(buttonByText(createDialog(wrapper), '新建行政班').element.disabled).toBe(true)
    finish({ data: { items: [], total: 2, page_size: 1 } })
    await flushPromises()
    expect(labelWith(createDialog(wrapper), '行政班').get('select').text()).not.toContain('旧候选')
    expect(buttonByText(createDialog(wrapper), '重试加载行政班')).toBeDefined()
    expect(admin.createClass).not.toHaveBeenCalled()
  })

  it('内嵌新建行政班：创建后加入下拉并自动选中，最终建号带新行政班', async () => {
    const wrapper = mountPage(); await flushPromises()
    await buttonByText(wrapper, '补录学生').trigger('click'); await flushPromises()
    await buttonByText(createDialog(wrapper), '新建行政班').trigger('click'); await flushPromises()
    expect(admin.listMajors).toHaveBeenCalledWith({ status: 'active', page: 1, page_size: 100 })
    await labelWith(classDialog(wrapper), '专业').get('select').setValue('1')
    await classDialog(wrapper).get('input[type="number"]').setValue('2026')
    await classDialog(wrapper).get('input[placeholder="如 24621601"]').setValue(' CS-02 ')
    await classDialog(wrapper).get('input[placeholder="如 2026级1班"]').setValue(' 计科2班 ')
    await classDialog(wrapper).get('input[placeholder="如：新生分班"]').setValue('  新生分班  ')
    await classDialog(wrapper).get('form').trigger('submit'); await flushPromises()
    expect(admin.createClass).toHaveBeenCalledWith({ code: 'CS-02', name: '计科2班', entry_year: 2026, major_id: 1, reason: '新生分班' })
    expect(wrapper.find('.roster-dialog--class').exists()).toBe(false)
    // 创建学生对话框保留，新班已自动选中。
    const classSelect = labelWith(createDialog(wrapper), '行政班').get('select')
    expect(classSelect.findAll('option').map(option => option.text())).toContain('计算机科学 · 2026级 · 计科2班（CS-02）')
    expect(classSelect.element.value).toBe('9')
    await createDialog(wrapper).get('input[placeholder="学生登录账号，须全校唯一"]').setValue('20240004')
    await createDialog(wrapper).findAll('.roster-form input')[1].setValue('丁同学')
    await createDialog(wrapper).get('input[placeholder="如：本学期补录学生"]').setValue('新生建号')
    await createDialog(wrapper).get('form').trigger('submit'); await flushPromises()
    expect(users.create).toHaveBeenCalledWith({ student_no: '20240004', real_name: '丁同学', role: 'student', administrative_class_id: 9, offering_id: 11, reason: '新生建号' })
  })

  it('逐行重置密码需要当前密码、原因与身份核验，只读教学班禁用入口', async () => {
    const wrapper = mountPage(); await flushPromises()
    await wrapper.findAll('tbody tr')[0].findAll('button').find(node => node.text() === '重置密码').trigger('click')
    const confirm = () => buttonByText(resetDialog(wrapper), '确认重置')
    expect(resetDialog(wrapper).text()).toContain('甲同学')
    expect(resetDialog(wrapper).text()).toContain('20240001')
    expect(confirm().element.disabled).toBe(true)
    await resetDialog(wrapper).get('input[placeholder="如：学生忘记密码"]').setValue('学生忘记密码')
    await resetDialog(wrapper).get('input[type="password"]').setValue('private-teacher-password')
    expect(confirm().element.disabled).toBe(true)
    await resetDialog(wrapper).get('input[type="checkbox"]').setValue(true)
    expect(confirm().element.disabled).toBe(false)
    await resetDialog(wrapper).get('form').trigger('submit'); await flushPromises()
    expect(users.resetPassword).toHaveBeenCalledWith(1, { current_password: 'private-teacher-password', reason: '学生忘记密码' })
    expect(wrapper.find('.ta-dialog').exists()).toBe(false)
    expect(toast).toHaveBeenCalled()
  })

  it('重置失败保留原因与身份信息，但立即清除已输入的当前密码', async () => {
    users.resetPassword.mockRejectedValueOnce({ response: { data: { detail: { message: '当前密码错误' } } } })
    const wrapper = mountPage(); await flushPromises()
    await wrapper.findAll('tbody tr')[0].findAll('button').find(node => node.text() === '重置密码').trigger('click')
    await resetDialog(wrapper).get('input[placeholder="如：学生忘记密码"]').setValue('学生忘记密码')
    await resetDialog(wrapper).get('input[type="password"]').setValue('wrong-private-password')
    await resetDialog(wrapper).get('input[type="checkbox"]').setValue(true)
    await resetDialog(wrapper).get('form').trigger('submit'); await flushPromises()
    expect(resetDialog(wrapper).text()).toContain('当前密码错误')
    expect(resetDialog(wrapper).get('input[placeholder="如：学生忘记密码"]').element.value).toBe('学生忘记密码')
    expect(resetDialog(wrapper).get('input[type="password"]').element.value).toBe('')
  })

  it('只读或已归档教学班禁用建号与重置，但保留历史查看与凭据下载', async () => {
    api.list.mockResolvedValue({ data: { items: [{ ...offerings[0], read_only: true }] } })
    const wrapper = mountPage(); await flushPromises()
    expect(wrapper.text()).toContain('当前教学班只读或未处于教学中')
    expect(wrapper.text()).toContain('只读')
    const createButton = buttonByText(wrapper, '补录学生')
    expect(createButton.element.disabled).toBe(true)
    await createButton.trigger('click')
    expect(admin.listClasses).not.toHaveBeenCalled()
    expect(wrapper.find('.roster-dialog--create').exists()).toBe(false)
    const resetButton = wrapper.findAll('tbody tr')[0].findAll('button').find(node => node.text() === '重置密码')
    expect(resetButton.element.disabled).toBe(true)
    const credentialButton = wrapper.findAll('tbody tr')[0].findAll('button').find(node => node.text() === '下载凭据')
    expect(credentialButton.element.disabled).toBe(false)
  })

  it('T10：继承教师工作台当前教学班上下文（2024重修班 36 人），不默认落到下学期 0 人计划班', async () => {
    const realisticOfferings = [
      { id: 204, course_title: 'Python 与 AI 实验全流程', class_name: '2025级人工智能1-2班（下学期计划）', code: 'AI101-2026-2027-2-01', term_name: '2026-2027 学年第二学期（春季）', term_status: 'planned', student_count: 0, status: 'active' },
      { id: 184, course_title: 'Python 与 AI 实验全流程', class_name: '2024级人工智能重修与平行班', code: 'AI101-2026-2027-1-04', term_name: '2026-2027 学年第一学期（秋季）', term_status: 'active', student_count: 36, status: 'active' },
    ]
    const roster36 = Array.from({ length: 36 }, (_, i) => ({ id: 500 + i, real_name: `学员${i + 1}`, student_no: `2024${String(i + 1).padStart(4, '0')}`, status: 'active' }))
    api.list.mockResolvedValue({ data: { items: realisticOfferings } })
    api.students.mockImplementation(id => Promise.resolve({ data: { items: Number(id) === 184 ? roster36 : [] } }))

    const teacherContext = useTeacherContext()
    teacherContext.setOffering(184)

    const wrapper = mountPage(); await flushPromises()
    expect(api.students).toHaveBeenCalledWith(184)
    expect(wrapper.get('.class-row.active').text()).toContain('AI101-2026-2027-1-04')
    const contextBar = wrapper.get('[data-testid="roster-class-context"]').text()
    expect(contextBar).toContain('2024级人工智能重修与平行班')
    expect(contextBar).toContain('AI101-2026-2027-1-04')
    expect(contextBar).toContain('2026-2027 学年第一学期（秋季）')
    expect(contextBar).toContain('当前工作台班级')
    expect(wrapper.get('.roster-summary').text()).toContain('36')
  })

  it('T10：无工作台上下文时优先当前活跃学期教学班而非下学期计划班；支持仅带 offering_id 的路由上下文', async () => {
    const realisticOfferings = [
      { id: 204, course_title: 'Python 与 AI 实验全流程', class_name: '下学期计划班', code: 'AI101-2026-2027-2-01', term_name: '2026-2027 学年第二学期（春季）', term_status: 'planned', student_count: 0, status: 'active' },
      { id: 184, course_title: 'Python 与 AI 实验全流程', class_name: '2024级重修与平行班', code: 'AI101-2026-2027-1-04', term_name: '2026-2027 学年第一学期（秋季）', term_status: 'active', student_count: 36, status: 'active' },
    ]
    api.list.mockResolvedValue({ data: { items: realisticOfferings } })
    api.students.mockResolvedValue({ data: { items: students } })

    const noContext = mountPage(); await flushPromises()
    expect(api.students).toHaveBeenCalledWith(184)
    expect(noContext.get('.class-row.active').text()).toContain('AI101-2026-2027-1-04')
    noContext.unmount()

    api.students.mockClear()
    nav.route.query = { offering_id: '204' }
    const queryContext = mountPage(); await flushPromises()
    expect(api.students).toHaveBeenCalledWith(204)
    expect(queryContext.get('.class-row.active').text()).toContain('AI101-2026-2027-2-01')
  })

  it('T10：补录学生表单标注必填星号、失焦即时校验并在修正后清除、明确说明提交禁用原因', async () => {
    const wrapper = mountPage(); await flushPromises()
    await buttonByText(wrapper, '补录学生').trigger('click'); await flushPromises()

    const dialog = createDialog(wrapper)
    const labels = dialog.findAll('.roster-form label').map(l => l.text())
    expect(labels[0]).toContain('学号')
    expect(labels[0]).toContain('*')
    expect(labels[1]).toContain('姓名')
    expect(labels[1]).toContain('*')
    expect(labels[2]).toContain('院系（可选）')
    expect(labels[2]).not.toContain('*')
    expect(labels[3]).toContain('行政班')
    expect(labels[3]).toContain('*')
    expect(labels[4]).toContain('操作原因')
    expect(labels[4]).toContain('*')

    // 空表单明确展示禁用原因与缺失项列表
    expect(dialog.get('[data-testid="create-missing-hint"]').text()).toContain('学号、姓名、行政班、操作原因')
    expect(buttonByText(wrapper, '创建并加入本班').attributes('title')).toContain('学号')

    // 失焦空学号 -> 显示行内报错与 aria-invalid；填入后立即清除
    const studentNoInput = dialog.get('input[placeholder="学生登录账号，须全校唯一"]')
    await studentNoInput.trigger('blur')
    await flushPromises()
    expect(createDialog(wrapper).get('[data-testid="create-error-student_no"]').text()).toContain('请填写学号')
    expect(createDialog(wrapper).get('input[placeholder="学生登录账号，须全校唯一"]').attributes('aria-invalid')).toBe('true')
    await createDialog(wrapper).get('input[placeholder="学生登录账号，须全校唯一"]').setValue('20249999')
    await flushPromises()
    expect(createDialog(wrapper).find('[data-testid="create-error-student_no"]').exists()).toBe(false)
    expect(createDialog(wrapper).get('input[placeholder="学生登录账号，须全校唯一"]').attributes('aria-invalid')).toBeUndefined()
    // 缺失项提示同步缩减，仅剩未填写字段
    expect(createDialog(wrapper).get('[data-testid="create-missing-hint"]').text()).not.toContain('学号')
    expect(createDialog(wrapper).get('[data-testid="create-missing-hint"]').text()).toContain('姓名、行政班、操作原因')
  })
})
