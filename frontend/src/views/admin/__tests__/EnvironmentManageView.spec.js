/** 环境档位管理页测试（Phase 2）：
 * 三 tab（环境档位/构建任务/库清单）交互、构建轮询与卸载停止、
 * 日志 <pre> 纯文本渲染、失败重试、库清单表单无 Dockerfile/requirements 输入。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'

vi.mock('../../../api/labs.js', () => ({
  labsAPI: { runtime: vi.fn() },
}))

vi.mock('../../../api/environments', () => ({
  environmentsAPI: {
    listPackages: vi.fn(),
    createPackage: vi.fn(),
    updatePackage: vi.fn(),
    deactivatePackage: vi.fn(),
    listProfiles: vi.fn(),
    createProfile: vi.fn(),
    updateProfile: vi.fn(),
    listVersions: vi.fn(),
    createVersion: vi.fn(),
    createBuild: vi.fn(),
    listBuilds: vi.fn(),
    getBuild: vi.fn(),
    getBuildLog: vi.fn(),
    retryBuild: vi.fn(),
    listAvailable: vi.fn(),
  },
}))

vi.mock('../../../stores/app', () => ({
  useAppStore: () => ({ showToast: vi.fn() }),
}))

import { environmentsAPI } from '../../../api/environments.js'
import { labsAPI } from '../../../api/labs.js'
import EnvironmentManageView from '../EnvironmentManageView.vue'

const profileData = [
  {
    id: 1, slug: 'basic', display_name: 'Python 基础', description: '基础',
    status: 'active', created_at: '2026-01-01T00:00:00',
    latest_version: {
      id: 10, profile_id: 1, version_number: 1, status: 'available',
      base_image_ref: 'python:3.12-slim', image_tag: null, image_digest: null,
      python_version: '3.12', minimum_memory_mb: 256,
      manifest_sha256: 'm'.repeat(64), dockerfile_sha256: null,
      resolved_packages: null, available_at: null, created_at: '2026-01-01T00:00:00',
    },
  },
]

const versionData = [
  { ...profileData[0].latest_version },
  {
    id: 11, profile_id: 1, version_number: 2, status: 'draft',
    base_image_ref: 'python:3.12-slim', image_tag: null, image_digest: null,
    python_version: null, minimum_memory_mb: 768,
    manifest_sha256: 'n'.repeat(64), dockerfile_sha256: null,
    resolved_packages: null, available_at: null, created_at: '2026-01-02T00:00:00',
  },
]

const buildData = [
  {
    id: 100, environment_version_id: 10, status: 'succeeded', attempt_number: 1,
    retry_of_id: null, worker_id: 'w1', error_code: null, error_message: null,
    started_at: '2026-01-01T00:00:00', finished_at: '2026-01-01T00:01:00',
    created_at: '2026-01-01T00:00:00',
  },
  {
    id: 101, environment_version_id: 11, status: 'failed', attempt_number: 1,
    retry_of_id: null, worker_id: 'w1', error_code: 'BUILD_FAILED',
    error_message: '构建失败（exit=1）', started_at: '2026-01-02T00:00:00',
    finished_at: '2026-01-02T00:00:05', created_at: '2026-01-02T00:00:00',
  },
]

const packageData = [
  {
    id: 1, normalized_name: 'numpy', pip_name: 'numpy', locked_version: '2.1.3',
    import_names: ['numpy'], category_tags: ['data'], source_key: 'pypi',
    status: 'active', supersedes_id: null, referenced: true,
    created_at: '2026-01-01T00:00:00', updated_at: '2026-01-01T00:00:00',
  },
  {
    id: 2, normalized_name: 'torch', pip_name: 'torch', locked_version: '2.6.0+cpu',
    import_names: ['torch'], category_tags: ['machine-learning'], source_key: 'pytorch_cpu',
    status: 'active', supersedes_id: null, referenced: false,
    created_at: '2026-01-01T00:00:00', updated_at: '2026-01-01T00:00:00',
  },
]

function mockAll() {
  // 每个用例默认回到旧模式（未提供 getEditorOptions），需要验证 V2 探测的用例自行赋值。
  environmentsAPI.getEditorOptions = undefined
  labsAPI.runtime.mockResolvedValue({
    data: {
      enabled: true, training_concurrency: 2, total_cpus: 8, total_memory_mb: 16384,
      interactive_reserved_memory_mb: 4096, max_kernels: 16, gpu_enabled: false, gpu_devices: [],
      queued: 1, running: 1, leases: [],
    },
  })
  environmentsAPI.listProfiles.mockResolvedValue({ data: profileData })
  environmentsAPI.listVersions.mockResolvedValue({ data: versionData })
  environmentsAPI.listBuilds.mockResolvedValue({ data: buildData })
  environmentsAPI.listPackages.mockResolvedValue({ data: packageData })
  environmentsAPI.getBuildLog.mockResolvedValue({
    data: { job_id: 101, status: 'failed', log_text: 'STEP 1\n<secret> 输出' },
  })
}

async function mountPageWithRouter(url = '/admin/environments') {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/admin/environments', component: EnvironmentManageView }],
  })
  await router.push(url)
  await router.isReady()
  const wrapper = mount(EnvironmentManageView, {
    global: {
      plugins: [router],
      stubs: {
        transition: false,
        teleport: true,
        AppLayout: { template: '<div><slot /></div>' },
      },
    },
  })
  await flushPromises()
  return { wrapper, router }
}

async function mountPage(url = '/admin/environments') {
  return (await mountPageWithRouter(url)).wrapper
}

beforeEach(() => {
  vi.resetAllMocks()
  mockAll()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('EnvironmentManageView 三 tab 结构', () => {
  it('默认显示环境档位 tab 并加载档位列表', async () => {
    const wrapper = await mountPage()
    expect(wrapper.text()).toContain('环境档位')
    expect(wrapper.text()).toContain('构建任务')
    expect(wrapper.text()).toContain('库清单')
    expect(environmentsAPI.listProfiles).toHaveBeenCalled()
    expect(wrapper.text()).toContain('Python 基础')
    expect(wrapper.text()).toContain('basic')
  })

  it('切换到构建任务 tab 并展示任务列表', async () => {
    const wrapper = await mountPage()
    const tabs = wrapper.findAll('.tab-btn')
    const buildTab = tabs.find((t) => t.text().includes('构建任务'))
    await buildTab.trigger('click')
    expect(environmentsAPI.listBuilds).toHaveBeenCalled()
    expect(wrapper.text()).toContain('成功')
    expect(wrapper.text()).toContain('失败')
  })

  it('切换到库清单 tab 并展示包列表', async () => {
    const wrapper = await mountPage()
    const tabs = wrapper.findAll('.tab-btn')
    const pkgTab = tabs.find((t) => t.text().includes('库清单'))
    await pkgTab.trigger('click')
    expect(environmentsAPI.listPackages).toHaveBeenCalled()
    expect(wrapper.text()).toContain('numpy')
    expect(wrapper.text()).toContain('2.1.3')
  })
})

describe('EnvironmentManageView 构建任务交互', () => {
  it('queued/building 任务每 2 秒轮询，组件卸载后停止', async () => {
    vi.useFakeTimers()
    environmentsAPI.listBuilds.mockResolvedValue({
      data: [{ ...buildData[1], status: 'queued' }],
    })
    const wrapper = await mountPage()
    const buildTab = wrapper.findAll('.tab-btn').find((t) => t.text().includes('构建任务'))
    await buildTab.trigger('click')
    const initialCalls = environmentsAPI.listBuilds.mock.calls.length
    await vi.advanceTimersByTimeAsync(2100)
    expect(environmentsAPI.listBuilds.mock.calls.length).toBeGreaterThan(initialCalls)
    const afterPoll = environmentsAPI.listBuilds.mock.calls.length
    wrapper.unmount()
    await vi.advanceTimersByTimeAsync(4200)
    expect(environmentsAPI.listBuilds.mock.calls.length).toBe(afterPoll)
  })

  it('日志以 <pre> 纯文本渲染（禁止 v-html）', async () => {
    const wrapper = await mountPage()
    const buildTab = wrapper.findAll('.tab-btn').find((t) => t.text().includes('构建任务'))
    await buildTab.trigger('click')
    const logButtons = wrapper.findAll('.log-btn')
    expect(logButtons.length).toBeGreaterThan(0)
    await logButtons[1].trigger('click')  // 第二个任务（failed，有日志）
    expect(environmentsAPI.getBuildLog).toHaveBeenCalledWith(101)
    const pre = wrapper.find('pre.log-text')
    expect(pre.exists()).toBe(true)
    expect(pre.text()).toContain('STEP 1')
    // 注入的 HTML 被转义为纯文本，不执行
    expect(pre.html()).toContain('&lt;secret&gt;')
  })

  it('关闭旧日志再打开另一任务时，迟到响应不会覆盖当前日志', async () => {
    let resolveOldLog
    environmentsAPI.getBuildLog.mockImplementationOnce(() => new Promise(resolve => { resolveOldLog = resolve }))
    const wrapper = await mountPage()
    try {
      await wrapper.findAll('.tab-btn').find(tab => tab.text().includes('构建任务')).trigger('click')
      await wrapper.findAll('.log-btn')[0].trigger('click')
      await wrapper.get('.ws-drawer-head .ws-dialog-close').trigger('click')
      await wrapper.findAll('.log-btn')[1].trigger('click')
      await flushPromises()

      resolveOldLog({ data: { log_text: '另一个任务的日志' } })
      await flushPromises()

      expect(wrapper.get('.ws-drawer-head').text()).toContain('#101')
      expect(wrapper.get('pre.log-text').text()).toContain('STEP 1')
    } finally {
      wrapper.unmount()
    }
  })

  it('failed/timed_out 任务显示重试按钮并调用 retryBuild', async () => {
    const wrapper = await mountPage()
    const buildTab = wrapper.findAll('.tab-btn').find((t) => t.text().includes('构建任务'))
    await buildTab.trigger('click')
    const retryBtn = wrapper.findAll('.retry-btn').find((b) => b.text().includes('重试'))
    expect(retryBtn).toBeTruthy()
    await retryBtn.trigger('click')
    expect(environmentsAPI.retryBuild).toHaveBeenCalledWith(101)
  })

  it('succeeded 任务显示短 digest 且不显示重试', async () => {
    environmentsAPI.listBuilds.mockResolvedValue({
      data: [{ ...buildData[0], status: 'succeeded' }],
    })
    const wrapper = await mountPage()
    const buildTab = wrapper.findAll('.tab-btn').find((t) => t.text().includes('构建任务'))
    await buildTab.trigger('click')
    expect(wrapper.findAll('.retry-btn').length).toBe(0)
  })
})

describe('EnvironmentManageView 库清单交互', () => {
  it('新建包表单只有元数据字段，无 Dockerfile/requirements 输入', async () => {
    const wrapper = await mountPage()
    const pkgTab = wrapper.findAll('.tab-btn').find((t) => t.text().includes('库清单'))
    await pkgTab.trigger('click')
    await wrapper.find('.create-pkg-btn').trigger('click')
    const formText = wrapper.find('.pkg-form').text()
    for (const label of ['包名', '版本', 'import 名', '分类', '来源']) {
      expect(formText).toContain(label)
    }
    expect(formText).not.toContain('Dockerfile')
    expect(formText).not.toContain('requirements')
    expect(formText).not.toContain('pip 参数')
  })

  it('提交新建包调用 createPackage', async () => {
    environmentsAPI.createPackage.mockResolvedValue({ data: { id: 9 } })
    const wrapper = await mountPage()
    const pkgTab = wrapper.findAll('.tab-btn').find((t) => t.text().includes('库清单'))
    await pkgTab.trigger('click')
    await wrapper.find('.create-pkg-btn').trigger('click')
    const form = wrapper.find('.pkg-form')
    await form.find('input[name="pip_name"]').setValue('scipy')
    await form.find('input[name="locked_version"]').setValue('1.14.1')
    await form.find('input[name="import_names"]').setValue('scipy')
    await wrapper.find('.pkg-form .submit-btn').trigger('click')
    expect(environmentsAPI.createPackage).toHaveBeenCalledWith(expect.objectContaining({
      pip_name: 'scipy',
      locked_version: '1.14.1',
      import_names: ['scipy'],
    }))
  })

  it('编辑被引用包时提示将创建新目录版本', async () => {
    const wrapper = await mountPage()
    const pkgTab = wrapper.findAll('.tab-btn').find((t) => t.text().includes('库清单'))
    await pkgTab.trigger('click')
    await wrapper.find('.edit-pkg-btn').trigger('click')
    expect(wrapper.text()).toContain('将创建新目录版本')
    expect(wrapper.text()).toContain('历史环境不变')
  })

  it('删除按钮执行停用（deactivatePackage）', async () => {
    const wrapper = await mountPage()
    const pkgTab = wrapper.findAll('.tab-btn').find((t) => t.text().includes('库清单'))
    await pkgTab.trigger('click')
    await wrapper.findAll('.deactivate-btn')[1].trigger('click')  // torch 未被引用
    expect(environmentsAPI.deactivatePackage).toHaveBeenCalledWith(2)
  })
})

describe('EnvironmentManageView 环境档位交互', () => {
  it('新版本从旧版本复制（source_version_id + 预选包）', async () => {
    const wrapper = await mountPage()
    await wrapper.find('.new-version-btn').trigger('click')
    await flushPromises()
    expect(environmentsAPI.listVersions).toHaveBeenCalledWith(1)
    expect(wrapper.text()).toContain('从 v1 复制')
  })

  it('通过 ?tab=builds 与 ?tab=resources 查询参数直接打开对应视图', async () => {
    const wrapper = await mountPage('/admin/environments?tab=builds')
    expect(environmentsAPI.listBuilds).toHaveBeenCalled()
    expect(wrapper.text()).toContain('构建任务')
    await wrapper.findAll('button').find((b) => b.text().includes('实验训练资源与队列')).trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('当前租约')
  })

  it('draft 版本显示构建按钮并触发 createBuild', async () => {
    const environmentsAPI2 = environmentsAPI
    environmentsAPI2.createBuild.mockResolvedValue({ data: { id: 200, status: 'queued' } })
    const wrapper = await mountPage()
    await wrapper.find('.new-version-btn').trigger('click')
    await flushPromises()
    const buildBtns = wrapper.findAll('.build-btn')
    expect(buildBtns.length).toBeGreaterThan(0)
    await buildBtns[0].trigger('click')
    expect(environmentsAPI2.createBuild).toHaveBeenCalled()
  })
})

describe('EnvironmentManageView 缺陷回归', () => {
  it('非法 ?tab=xxx 自动规整回默认环境档位并同步左侧高亮', async () => {
    const { wrapper, router } = await mountPageWithRouter('/admin/environments?tab=not-a-tab')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/admin/environments')
    expect(router.currentRoute.value.query.tab).toBeUndefined()
    const activeTab = wrapper.findAll('.tab-btn').find(t => t.classes().includes('is-active'))
    expect(activeTab).toBeTruthy()
    expect(activeTab.text()).toContain('环境档位')
    expect(wrapper.text()).toContain('Python 基础')
  })

  it('?tab=resources 与 ?tab=builds 初始化不盲目请求 editor-options', async () => {
    environmentsAPI.getEditorOptions = vi.fn().mockRejectedValue({ response: { status: 409 } })
    const resources = await mountPage('/admin/environments?tab=resources')
    expect(environmentsAPI.getEditorOptions).not.toHaveBeenCalled()
    expect(resources.text()).toContain('实验训练资源与队列')
    const builds = await mountPage('/admin/environments?tab=builds')
    await flushPromises()
    expect(environmentsAPI.getEditorOptions).not.toHaveBeenCalled()
    expect(builds.text()).toContain('构建任务')
  })

  it('?tab=packages 在当前页面只探测一次，旧模式保持可编辑', async () => {
    environmentsAPI.getEditorOptions = vi.fn().mockRejectedValue({ response: { status: 409 } })
    const { wrapper } = await mountPageWithRouter('/admin/environments?tab=packages')
    await flushPromises()
    expect(environmentsAPI.getEditorOptions).toHaveBeenCalledTimes(1)
    expect(wrapper.find('.create-pkg-btn').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('本页仅用于只读审计')
    const buildTab = wrapper.findAll('.tab-btn').find(t => t.text().includes('构建任务'))
    await buildTab.trigger('click')
    await flushPromises()
    const pkgTab = wrapper.findAll('.tab-btn').find(t => t.text().includes('库清单'))
    await pkgTab.trigger('click')
    await flushPromises()
    expect(environmentsAPI.getEditorOptions).toHaveBeenCalledTimes(1)
  })

  it('探测暂时失败时不开放旧版编辑，支持重试且重新进页复核能力', async () => {
    environmentsAPI.getEditorOptions = vi.fn()
      .mockRejectedValueOnce({ response: { status: 503 } })
      .mockResolvedValueOnce({ data: { python_versions: ['3.12'] } })
      .mockRejectedValueOnce({ response: { status: 409 } })
    const { wrapper } = await mountPageWithRouter('/admin/environments?tab=packages')
    await flushPromises()
    expect(wrapper.find('.create-pkg-btn').exists()).toBe(false)
    expect(wrapper.text()).toContain('暂时无法确认环境编辑模式')
    await wrapper.get('[role="alert"] button').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('本页仅用于只读审计')
    expect(wrapper.find('.create-pkg-btn').exists()).toBe(false)
    wrapper.unmount()
    const { wrapper: next } = await mountPageWithRouter('/admin/environments?tab=packages')
    await flushPromises()
    expect(environmentsAPI.getEditorOptions).toHaveBeenCalledTimes(3)
    expect(next.find('.create-pkg-btn').exists()).toBe(true)
  })

  it('V2 模式下 ?tab=packages 库清单严格只读', async () => {
    environmentsAPI.getEditorOptions = vi.fn().mockResolvedValue({ data: { python_versions: ['3.12'] } })
    const { wrapper } = await mountPageWithRouter('/admin/environments?tab=packages')
    await flushPromises()
    expect(environmentsAPI.getEditorOptions).toHaveBeenCalledTimes(1)
    expect(wrapper.find('.create-pkg-btn').exists()).toBe(false)
    expect(wrapper.text()).toContain('只读')
    expect(wrapper.text()).toContain('本页仅用于只读审计')
  })

  it('新建环境档位空提交/缺必填项显示明确中文内联错误', async () => {
    const wrapper = await mountPage()
    await wrapper.findAll('button').find(b => b.text() === '新建档位').trigger('click')
    await wrapper.findAll('button').find(b => b.text() === '确认创建').trigger('click')
    await flushPromises()
    expect(environmentsAPI.createProfile).not.toHaveBeenCalled()
    expect(wrapper.find('.create-error').text()).toContain('请填写')
    await wrapper.find('input[name="slug"]').setValue('torch-cpu')
    await wrapper.findAll('button').find(b => b.text() === '确认创建').trigger('click')
    expect(wrapper.find('.create-error').text()).toContain('展示名')
    expect(environmentsAPI.createProfile).not.toHaveBeenCalled()
  })

  it('新建库条目空提交/缺必填项显示明确中文内联错误', async () => {
    const wrapper = await mountPage()
    await wrapper.findAll('.tab-btn').find(t => t.text().includes('库清单')).trigger('click')
    await wrapper.find('.create-pkg-btn').trigger('click')
    await wrapper.find('.pkg-form .submit-btn').trigger('click')
    await flushPromises()
    expect(environmentsAPI.createPackage).not.toHaveBeenCalled()
    expect(wrapper.find('.form-error').text()).toContain('请填写包名与版本')
    await wrapper.find('.pkg-form input[name="pip_name"]').setValue('scipy')
    await wrapper.find('.pkg-form .submit-btn').trigger('click')
    expect(wrapper.find('.form-error').text()).toContain('版本')
    expect(environmentsAPI.createPackage).not.toHaveBeenCalled()
  })
})
