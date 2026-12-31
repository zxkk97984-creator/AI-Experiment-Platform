/** BUG-05：未显式指定 offering_id 时，成绩管理/课程资料应默认选中活跃可写教学班 */
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { pickDefaultOffering } from '../../utils/courseOffering.js'

const mocks = vi.hoisted(() => ({
  gradebookOfferings: vi.fn(), read: vi.fn(), configure: vi.fn(), restoreDefault: vi.fn(),
  entries: vi.fn(), adjustment: vi.fn(), publish: vi.fn(), archive: vi.fn(),
  snapshots: vi.fn(), snapshot: vi.fn(), export: vi.fn(), preflight: vi.fn(),
  downloadBlob: vi.fn(), routerReplace: vi.fn(), routerPush: vi.fn(),
  coursesList: vi.fn(), coursesGet: vi.fn(),
  materialOfferings: vi.fn(), materialList: vi.fn(), materialChapters: vi.fn(),
  materialActivities: vi.fn(), materialActivityOptions: vi.fn(),
  route: { path: '/admin/courses/7/manage', params: {}, query: {} },
  user: { role: 'admin', id: 1, real_name: '管理员' },
}))

vi.mock('../../api/gradebook.js', () => ({ gradebookAPI: {
  offerings: mocks.gradebookOfferings, read: mocks.read, configure: mocks.configure,
  restoreDefault: mocks.restoreDefault, entries: mocks.entries, adjustment: mocks.adjustment,
  publish: mocks.publish, archive: mocks.archive, snapshots: mocks.snapshots,
  snapshot: mocks.snapshot, export: mocks.export,
} }))
vi.mock('../../api/courses.js', () => ({ coursesAPI: {
  list: mocks.coursesList, get: mocks.coursesGet,
} }))
vi.mock('../../api/courseMaterials.js', () => ({ courseMaterialsAPI: {
  list: mocks.materialList, chapters: mocks.materialChapters, offerings: mocks.materialOfferings,
  activities: mocks.materialActivities, activityOptions: mocks.materialActivityOptions,
  access: vi.fn(), create: vi.fn(), update: vi.fn(), upload: vi.fn(), archive: vi.fn(), link: vi.fn(), unlink: vi.fn(),
} }))
vi.mock('../../components/teacher/gradebook/preflight.js', async (original) => ({
  ...(await original()), requestGradebookPreflight: mocks.preflight,
}))
vi.mock('../../stores/auth.js', () => ({ useAuthStore: () => ({
  get user() { return mocks.user },
  get role() { return mocks.user.role },
  get isAdmin() { return mocks.user.role === 'admin' },
  get isTeacher() { return mocks.user.role === 'teacher' },
  get isStudent() { return mocks.user.role === 'student' },
}) }))
vi.mock('vue-router', () => ({
  useRoute: () => mocks.route,
  useRouter: () => ({ replace: mocks.routerReplace, push: mocks.routerPush }),
  onBeforeRouteLeave: vi.fn(),
  onBeforeRouteUpdate: vi.fn(),
}))
vi.mock('../../api/accountManagement.js', async (original) => ({
  ...(await original()), downloadBlob: mocks.downloadBlob,
}))

import GradebookView from '../GradebookView.vue'
import CourseMaterialsView from '../shared/CourseMaterialsView.vue'

// 高 id 的只读/已归档旧学期班排在前面，低 id 的活跃在授班排在后面。
const archivedReadonly = { id: 49, course_id: 7, course_title: '共享课程', class_name: '旧学期只读班',
  term_name: '2025 秋季', status: 'active', term_status: 'closed', read_only: true }
const activeOffering = { id: 41, course_id: 7, course_title: '共享课程', class_name: '活跃 60 人班',
  term_name: '2026 秋季', status: 'active', term_status: 'active', read_only: false }
const allReadonly = { id: 50, course_id: 7, course_title: '共享课程', class_name: '已归档测试班',
  term_name: '2024 秋季', status: 'archived', term_status: 'active', read_only: true }

const bookData = {
  offering_id: 41, revision: 1, read_only: false, config_saved: true, roster_count: 0,
  config: [], sources: [], draft: { rows: [], blockers: [], preview_hash: 'b'.repeat(64) }, snapshot: null,
}

const mounted = []
function mountView(component, options = {}) {
  const { global: optionGlobal = {}, ...rest } = options
  const wrapper = mount(component, {
    attachTo: document.body,
    ...rest,
    global: {
      ...optionGlobal,
      stubs: { Teleport: true, AppLayout: { template: '<div><slot /></div>' }, ...(optionGlobal.stubs || {}) },
    },
  })
  mounted.push(wrapper)
  return wrapper
}

async function mountGradebook(routeQuery = {}) {
  mocks.route = { path: '/admin/courses/7/manage', params: {}, query: { tab: 'grades', ...routeQuery } }
  const wrapper = mountView(GradebookView)
  await flushPromises()
  return wrapper
}

async function mountMaterials(offeringId = '') {
  mocks.route = { path: '/admin/courses/7/manage', params: {}, query: { tab: 'materials' } }
  const wrapper = mountView(CourseMaterialsView, { props: { embedded: true, courseId: '7', offeringId } })
  await flushPromises()
  return wrapper
}

describe('默认教学班选择 pickDefaultOffering', () => {
  it('优先选择 active、未只读且学期未关闭的教学班，忽略排在前面的高 id 只读班', () => {
    expect(pickDefaultOffering([archivedReadonly, activeOffering])).toBe(activeOffering)
    expect(pickDefaultOffering([archivedReadonly, allReadonly])).toBe(archivedReadonly)
  })

  it('按优先级阶梯依次回退：active 只读班 → 非只读班 → 首个班 -> null', () => {
    const activeReadonlyClosed = { id: 60, status: 'active', read_only: true, term_status: 'closed' }
    const activeReadonlyOpen = { id: 61, status: 'active', read_only: true, term_status: 'active' }
    const archivedWritable = { id: 62, status: 'archived', read_only: false }
    // 第 2 级只看 status === 'active'，同桶保持输入顺序；学期未关闭只在第 1 级参与判断。
    expect(pickDefaultOffering([activeReadonlyClosed, activeReadonlyOpen])).toBe(activeReadonlyClosed)
    expect(pickDefaultOffering([activeReadonlyOpen])).toBe(activeReadonlyOpen)
    expect(pickDefaultOffering([activeReadonlyClosed, archivedWritable])).toBe(activeReadonlyClosed)
    expect(pickDefaultOffering([allReadonly, archivedWritable])).toBe(archivedWritable)
    expect(pickDefaultOffering([allReadonly])).toBe(allReadonly)
    expect(pickDefaultOffering([{ id: 70, term_closed: true, status: 'active', read_only: false }, activeOffering])).toBe(activeOffering)
    expect(pickDefaultOffering([])).toBeNull()
  })
})

describe('成绩管理默认选中活跃教学班', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    mocks.preflight.mockResolvedValue(null)
    mocks.gradebookOfferings.mockResolvedValue({ data: { items: [archivedReadonly, activeOffering] } })
    mocks.read.mockResolvedValue({ data: bookData })
    mocks.snapshots.mockResolvedValue({ data: { items: [] } })
  })
  afterEach(() => {
    for (const wrapper of mounted.splice(0)) wrapper.unmount()
    document.body.innerHTML = ''
  })

  it('未指定 offering_id 时默认加载活跃可写班并同步到地址栏', async () => {
    const wrapper = await mountGradebook()
    expect(mocks.read.mock.calls[0][0]).toBe('41')
    expect(mocks.read.mock.calls[0][0]).not.toBe('49')
    expect(wrapper.get('.offering-picker').text()).toContain('活跃 60 人班')
    expect(mocks.routerReplace).toHaveBeenCalledWith({
      path: '/admin/courses/7/manage', query: { tab: 'grades', offering_id: '41' },
    })
  })

  it('显式传入 ?offering_id=49 时尊重用户指定的只读班', async () => {
    const wrapper = await mountGradebook({ offering_id: '49' })
    expect(mocks.read.mock.calls[0][0]).toBe('49')
    expect(mocks.routerReplace).not.toHaveBeenCalled()
    expect(wrapper.get('.offering-picker').text()).toContain('旧学期只读班')
  })
})

describe('课程资料默认选中活跃教学班', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    mocks.materialOfferings.mockResolvedValue({ data: { items: [archivedReadonly, activeOffering] } })
    mocks.materialList.mockResolvedValue({ data: { items: [], can_edit: false, total: 0 } })
    mocks.materialChapters.mockResolvedValue({ data: [] })
    mocks.materialActivities.mockResolvedValue({ data: [] })
    mocks.materialActivityOptions.mockResolvedValue({ data: [] })
  })
  afterEach(() => {
    for (const wrapper of mounted.splice(0)) wrapper.unmount()
    document.body.innerHTML = ''
  })

  it('未指定 offering_id 时默认加载活跃可写班，而不是排在前面的只读班', async () => {
    const wrapper = await mountMaterials()
    expect(mocks.materialList).toHaveBeenCalledWith('7', expect.objectContaining({ offering_id: '41' }))
    expect(mocks.materialActivities).toHaveBeenCalledWith('41')
    expect(wrapper.findAll('select')[0].element.value).toBe('41')
  })

  it('显式传入 offering_id=49 时仍按指定班级读取资料与活动', async () => {
    await mountMaterials('49')
    expect(mocks.materialList).toHaveBeenCalledWith('7', expect.objectContaining({ offering_id: '49' }))
    expect(mocks.materialActivities).toHaveBeenCalledWith('49')
  })
})
