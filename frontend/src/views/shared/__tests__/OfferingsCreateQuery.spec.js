/** BUG-07 / BUG-22：授课安排 ?create=1 参数同步与浏览器后退关闭新建弹窗 */
import { flushPromises, mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import OfferingsView from '../OfferingsView.vue'

const mocks = vi.hoisted(() => ({
  list: vi.fn(), options: vi.fn(), create: vi.fn(), clientGet: vi.fn(),
}))

vi.mock('../../../api/client.js', () => ({ default: { get: mocks.clientGet } }))
vi.mock('../../../api/offerings.js', () => ({ offeringsAPI: {
  list: mocks.list, options: mocks.options, create: mocks.create,
} }))
vi.mock('../../../api/courses.js', () => ({ coursesAPI: { list: vi.fn() } }))
vi.mock('../../../stores/auth.js', () => ({ useAuthStore: () => ({
  role: 'admin', isAdmin: true, isTeacher: false, isStudent: false,
  user: { id: 501, role: 'admin' },
}) }))

const wrappers = []
const routes = [
  { path: '/admin/offerings', component: { template: '<div />' } },
  { path: '/admin/offerings/:id', component: { template: '<div />' } },
]

function makeRouter() {
  return createRouter({ history: createMemoryHistory(), routes })
}

async function mountWithRouter(router) {
  const wrapper = mount(OfferingsView, {
    attachTo: document.body,
    global: {
      plugins: [router],
      stubs: {
        AppLayout: { template: '<div><slot /></div>' },
        Teleport: { props: ['to', 'disabled'], template: '<slot />' },
        RouterLink: true,
      },
    },
  })
  wrappers.push(wrapper)
  await flushPromises()
  return wrapper
}

async function mountAt(path) {
  const router = makeRouter()
  await router.push(path)
  await router.isReady()
  const wrapper = await mountWithRouter(router)
  return { router, wrapper }
}

async function settle() {
  await flushPromises()
  await nextTick()
  await flushPromises()
}

async function pickOption(wrapper, opener, text) {
  await wrapper.get(`[aria-label="${opener}"]`).trigger('click')
  await flushPromises()
  const row = wrapper.findAll('.candidate-row').find(item => item.text().includes(text))
  expect(row, `候选 ${text}`).toBeDefined()
  await row.get('input').setValue(true)
  const confirm = wrapper.findAll('button').find(item => item.text() === '确认选择')
  await confirm.trigger('click')
  await flushPromises()
}

async function fillAndSubmit(wrapper) {
  await wrapper.get('#admin-create-offering select').setValue('1')
  await pickOption(wrapper, '选择课程', '共享课程')
  await pickOption(wrapper, '选择授课教师', '张老师')
  await wrapper.get('[aria-label="教学班名称"]').setValue('新建教学班')
  await wrapper.get('[aria-label="教学班编码"]').setValue('NEW-1')
  await wrapper.get('#admin-create-offering').trigger('submit')
  await flushPromises()
}

beforeEach(() => {
  vi.resetAllMocks()
  mocks.list.mockResolvedValue({ data: { items: [], total: 0 } })
  mocks.options.mockResolvedValue({ data: { items: [] } })
  mocks.create.mockResolvedValue({ data: { id: 3, class_name: '新建教学班', code: 'NEW-1' } })
  mocks.clientGet.mockImplementation((path) => {
    if (path === '/academic-terms') {
      return Promise.resolve({ data: { items: [{ id: 1, name: '2026 秋季', status: 'active' }], total: 1 } })
    }
    if (path === '/courses') {
      return Promise.resolve({ data: { items: [{ id: 7, name: '共享课程', title: '共享课程', code: 'CS-7' }], total: 1 } })
    }
    if (path === '/users') {
      return Promise.resolve({ data: { items: [{ id: 9, real_name: '张老师', username: 'teacher9', status: 'active' }], total: 1 } })
    }
    return Promise.resolve({ data: { items: [], total: 0 } })
  })
})

afterEach(() => {
  for (const wrapper of wrappers.splice(0)) wrapper.unmount()
  document.body.innerHTML = ''
})

describe('授课安排新建教学班查询参数与弹窗联动', () => {
  it('管理员携带 ?create=1 进入时自动打开新建弹窗', async () => {
    const { router, wrapper } = await mountAt('/admin/offerings?create=1')
    expect(wrapper.find('#admin-create-offering').exists()).toBe(true)
    expect(router.currentRoute.value.query.create).toBe('1')
  })

  it('创建教学班成功后弹窗关闭，create 参数被一次性彻底清除', async () => {
    const { router, wrapper } = await mountAt('/admin/offerings?create=1')
    const replaceSpy = vi.spyOn(router, 'replace')
    expect(wrapper.find('#admin-create-offering').exists()).toBe(true)

    await fillAndSubmit(wrapper)
    await settle()
    await vi.waitFor(() => {
      expect(router.currentRoute.value.query.create).toBeUndefined()
    })

    expect(mocks.create).toHaveBeenCalledWith({
      course_id: 7, academic_term_id: 1, teacher_id: 9, code: 'NEW-1', name: '新建教学班',
    })
    expect(wrapper.find('#admin-create-offering').exists()).toBe(false)
    expect(router.currentRoute.value.query.create).toBeUndefined()
    expect(router.currentRoute.value.fullPath).toBe('/admin/offerings')
    expect(wrapper.text()).toContain('课程教学班已创建')
    // 只发生一次 URL 同步，且不再把尚未更新的 route.query.create 写回。
    expect(replaceSpy).toHaveBeenCalledTimes(1)
    expect(replaceSpy).toHaveBeenCalledWith({ query: {} })
  })

  it('取消关闭后清除 create 参数，再次导航到 ?create=1 可重新打开弹窗', async () => {
    const { router, wrapper } = await mountAt('/admin/offerings?create=1')
    expect(wrapper.find('#admin-create-offering').exists()).toBe(true)

    await wrapper.get('[data-cancel]').trigger('click')
    await settle()
    await vi.waitFor(() => {
      expect(router.currentRoute.value.query.create).toBeUndefined()
    })
    expect(wrapper.find('#admin-create-offering').exists()).toBe(false)
    expect(router.currentRoute.value.query.create).toBeUndefined()

    await router.push('/admin/offerings?create=1')
    await settle()
    expect(wrapper.find('#admin-create-offering').exists()).toBe(true)
  })

  it('弹窗打开时浏览器后退回到 /admin/offerings 会自动关闭弹窗', async () => {
    const router = makeRouter()
    await router.push('/admin/offerings')
    await router.isReady()
    await router.push('/admin/offerings?create=1')
    await settle()
    const wrapper = await mountWithRouter(router)
    expect(wrapper.find('#admin-create-offering').exists()).toBe(true)

    router.back()
    await vi.waitFor(() => {
      expect(router.currentRoute.value.query.create).toBeUndefined()
    })
    await flushPromises()
    await nextTick()
    expect(router.currentRoute.value.fullPath).toBe('/admin/offerings')
    expect(wrapper.find('#admin-create-offering').exists()).toBe(false)
  })
})
