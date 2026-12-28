import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { defineComponent, h, nextTick, ref } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'

const apiMocks = vi.hoisted(() => ({
  auth: {
    login: vi.fn(),
    logout: vi.fn(),
    refresh: vi.fn(),
    me: vi.fn(),
  },
  users: {
    get: vi.fn(),
    create: vi.fn(),
    update: vi.fn(),
    resetPassword: vi.fn(),
  },
  administrative: {
    listClasses: vi.fn(),
    listMajors: vi.fn(),
    createClass: vi.fn(),
  },
  offerings: {
    options: vi.fn(),
  },
  academics: {
    listTerms: vi.fn(),
    createTerm: vi.fn(),
    updateTerm: vi.fn(),
    closeTerm: vi.fn(),
    reopenTerm: vi.fn(),
  },
  exams: {
    list: vi.fn(),
  },
  environments: {
    getEditorOptions: vi.fn(),
    getBuildReadiness: vi.fn(),
    getProfile: vi.fn(),
    createProfile: vi.fn(),
    getDraft: vi.fn(),
    saveDraft: vi.fn(),
    buildDraft: vi.fn(),
    publish: vi.fn(),
    retryBuild: vi.fn(),
    updateProfile: vi.fn(),
    getBuildLog: vi.fn(),
    listBuilds: vi.fn(),
  },
  account: {
    profile: vi.fn(),
    updateProfile: vi.fn(),
    batch: vi.fn(),
    batches: vi.fn(),
    confirm: vi.fn(),
    report: vi.fn(),
    preview: vi.fn(),
    previewReset: vi.fn(),
    previewResetFile: vi.fn(),
    audit: vi.fn(),
    policy: vi.fn(),
  },
  practice: {
    getSettings: vi.fn(),
    updateSettings: vi.fn(),
    getAiPreflight: vi.fn(),
    getUsage: vi.fn(),
  },
  practiceSocial: {
    getOverview: vi.fn(),
  },
  toast: vi.fn(),
}))

vi.mock('../../api/auth.js', () => ({ authAPI: apiMocks.auth }))
vi.mock('../../api/users.js', () => ({ usersAPI: apiMocks.users }))
vi.mock('../../api/administrative.js', () => ({ administrativeAPI: apiMocks.administrative }))
vi.mock('../../api/offerings.js', () => ({ offeringsAPI: apiMocks.offerings }))
vi.mock('../../api/academics.js', () => ({ academicsAPI: apiMocks.academics }))
vi.mock('../../api/exams.js', () => ({ examsAPI: apiMocks.exams }))
vi.mock('../../api/environments.js', () => ({ environmentsAPI: apiMocks.environments }))
vi.mock('../../api/accountManagement.js', async (original) => ({
  ...await original(),
  accountAPI: apiMocks.account,
}))
vi.mock('../../api/practice.js', () => ({
  practiceAPI: {},
  adminPracticeAPI: apiMocks.practice,
  practiceSocialAPI: apiMocks.practiceSocial,
}))

import { useAuthStore } from '../../stores/auth.js'
import { resetAdminContext, useAdminContext } from '../../stores/adminContext.js'
import {
  clearDraftSources,
  hasDirtyDrafts,
  installLeaveGuard,
  saveDirtyAndLeave,
  useLeaveGuard,
} from '../../composables/useLeaveGuard.js'
import { formatDateTime } from '../../utils/format.js'
import AppLayout from '../../components/layout/AppLayout.vue'
import DsSelect from '../../components/ui/DsSelect.vue'
import ConfirmDialog from '../../components/ui/ConfirmDialog.vue'
import WsDialog from '../../components/workspace/WsDialog.vue'
import WsDrawer from '../../components/workspace/WsDrawer.vue'
import TeacherDialog from '../../components/teacher/ui/TeacherDialog.vue'
import TeacherDrawer from '../../components/teacher/ui/TeacherDrawer.vue'
import UserEditView from '../admin/UserEditView.vue'
import EnvironmentEditorPanel from '../../components/admin/environment/EnvironmentEditorPanel.vue'
import BuildTaskPanel from '../../components/admin/environment/BuildTaskPanel.vue'
import AcademicTermsPanel from '../../components/admin/AcademicTermsPanel.vue'
import ProfileView from '../ProfileView.vue'
import TeacherAccountPage from '../../components/account/TeacherAccountPage.vue'
import BatchDetailView from '../admin/BatchDetailView.vue'
import AccountOperationsView from '../admin/AccountOperationsView.vue'
import PracticeSettingsView from '../admin/PracticeSettingsView.vue'
import PracticeUsageView from '../admin/PracticeUsageView.vue'

enableAutoUnmount(afterEach)

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const srcDir = path.resolve(__dirname, '../..')

function makeEnvProfile(overrides = {}) {
  return {
    id: 1,
    slug: 'data-env',
    display_name: '数据分析环境',
    description: '基础分析环境',
    status: 'active',
    current_version: null,
    draft: {
      profile_id: 1,
      revision: 1,
      state: 'editing',
      python_version: '3.12',
      minimum_memory_mb: 256,
      requested_spec: { schema_version: 1, python_packages: [], system_packages: [] },
      capabilities: {
        can_edit_draft: true,
        can_edit_profile: true,
        can_build: true,
        can_publish: false,
        can_retry: false,
        can_abandon_draft: true,
        can_rollback: false,
      },
    },
    versions: [],
    capabilities: { can_edit_draft: true, can_edit_profile: true },
    ...overrides,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  sessionStorage.clear()
  clearDraftSources()
  resetAdminContext()
  setActivePinia(createPinia())
  document.body.innerHTML = ''
  document.body.style.overflow = ''
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  clearDraftSources()
  resetAdminContext()
  document.body.innerHTML = ''
  document.body.style.overflow = ''
})

describe('UI-10: global CSS shadow tokens', () => {
  it('removes self-referential --shadow-sm/md/lg cycles from style.css', () => {
    const css = fs.readFileSync(path.join(srcDir, 'style.css'), 'utf8')
    expect(css).not.toMatch(/--shadow-sm:\s*var\(--shadow-sm\)/)
    expect(css).not.toMatch(/--shadow-md:\s*var\(--shadow-md\)/)
    expect(css).not.toMatch(/--shadow-lg:\s*var\(--shadow-lg\)/)
    expect(css).toMatch(/--shadow-xs:\s*var\(--shadow-sm\)/)
    expect(css).toMatch(/--shadow-xl:\s*var\(--shadow-lg\)/)
  })
})

describe('UI-09 / UI-37 / UI-41: shared overlay components', () => {
  it('UI-09: DsSelect raises .ds-select-menu to z-index 1200 and preserves Escape/Tab inside WsDialog, WsDrawer, TeacherDialog, TeacherDrawer', async () => {
    const dsSelectSrc = fs.readFileSync(path.join(srcDir, 'components/ui/DsSelect.vue'), 'utf8')
    expect(dsSelectSrc).toMatch(/\.ds-select-menu\s*\{[^}]*z-index:\s*1200\b/)

    const cases = [
      { name: 'WsDialog', comp: WsDialog, rootId: 'app-overlay-root' },
      { name: 'WsDrawer', comp: WsDrawer, rootId: 'app-overlay-root' },
      { name: 'TeacherDialog', comp: TeacherDialog, rootId: 'teacher-overlay-root' },
      { name: 'TeacherDrawer', comp: TeacherDrawer, rootId: 'teacher-overlay-root' },
    ]

    for (const { name, comp, rootId } of cases) {
      document.body.innerHTML = `<div id="${rootId}"></div>`
      const open = ref(true)
      const val = ref('a')
      const Host = defineComponent({
        setup() {
          return () => h(comp, {
            modelValue: open.value,
            'onUpdate:modelValue': (v) => { open.value = v },
            title: `${name} 测试`,
          }, {
            default: () => h(DsSelect, {
              modelValue: val.value,
              'onUpdate:modelValue': (v) => { val.value = v },
              'aria-label': '测试选择',
            }, {
              default: () => [
                h('option', { value: 'a' }, '选项 A'),
                h('option', { value: 'b' }, '选项 B'),
              ],
            }),
          })
        },
      })
      const wrapper = mount(Host, { attachTo: document.body })
      await flushPromises()

      const trigger = document.querySelector('.ds-select-trigger')
      expect(trigger, `${name} should render DsSelect trigger`).not.toBeNull()
      trigger.click()
      await flushPromises()

      const menuOpt = document.querySelector('.ds-select-menu [role="option"]')
      expect(menuOpt, `${name} should open .ds-select-menu`).not.toBeNull()
      menuOpt.focus()

      // Escape closes DsSelect menu without closing host overlay
      menuOpt.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
      await flushPromises()
      expect(document.querySelector('.ds-select-menu')).toBeNull()
      expect(open.value, `${name} must stay open on Escape from DsSelect`).toBe(true)

      // Tab inside DsSelect closes DsSelect menu without getting trapped by overlay
      trigger.click()
      await flushPromises()
      const menuOpt2 = document.querySelector('.ds-select-menu [role="option"]')
      expect(menuOpt2).not.toBeNull()
      menuOpt2.focus()
      menuOpt2.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true }))
      await flushPromises()
      expect(document.querySelector('.ds-select-menu')).toBeNull()
      expect(open.value).toBe(true)

      wrapper.unmount()
    }
  })

  it('UI-37: ConfirmDialog guards busy on Escape/backdrop and teleports to #app-overlay-root with elevated z-index', async () => {
    const src = fs.readFileSync(path.join(srcDir, 'components/ui/ConfirmDialog.vue'), 'utf8')
    const zMatch = src.match(/\.confirm-backdrop\s*\{[^}]*z-index:\s*(\d+)/)
    expect(Number(zMatch?.[1] || 0)).toBeGreaterThanOrEqual(1100)

    document.body.innerHTML = '<div id="app-overlay-root"></div>'
    const wrapper = mount(ConfirmDialog, {
      attachTo: document.body,
      props: { title: '确认发布', message: '发布后立即生效', busy: true },
    })
    await flushPromises()

    const backdrop = document.querySelector('#app-overlay-root .confirm-backdrop')
    expect(backdrop).not.toBeNull()

    // While busy: Escape and backdrop click do not emit cancel
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    backdrop.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await flushPromises()
    expect(wrapper.emitted('cancel')).toBeUndefined()

    // When no longer busy: Escape and backdrop click emit cancel
    await wrapper.setProps({ busy: false })
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    backdrop.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await flushPromises()
    expect(wrapper.emitted('cancel')).toHaveLength(2)
  })

  it('UI-41: WsDrawer restores focus with { preventScroll: true } on close', async () => {
    document.body.innerHTML = '<button id="toc-trigger">目录</button><div id="app-overlay-root"></div>'
    const trigger = document.getElementById('toc-trigger')
    trigger.focus()
    const focusSpy = vi.spyOn(trigger, 'focus')

    const wrapper = mount(WsDrawer, {
      attachTo: document.body,
      props: { modelValue: true, title: '题目目录' },
    })
    await nextTick()
    focusSpy.mockClear()

    await wrapper.setProps({ modelValue: false })
    await nextTick()
    expect(focusSpy).toHaveBeenCalledWith({ preventScroll: true })
  })
})

describe('UI-34: auth tryRestoreSession deduplication and cross-account peerApply', () => {
  it('keeps peerApply working after cross-account identity change during restore and stops after logout', async () => {
    let channel
    vi.stubGlobal('BroadcastChannel', class {
      constructor() { channel = this }
      postMessage() {}
    })
    apiMocks.auth.logout.mockResolvedValue({})
    localStorage.setItem('user', JSON.stringify({ id: 1, role: 'student' }))
    setActivePinia(createPinia())
    const auth = useAuthStore()

    // Server cookie belongs to user 2 (teacher), differing from stale localStorage user 1
    apiMocks.auth.refresh.mockResolvedValueOnce({
      data: { access_token: 'tok-user2-v1', user: { id: 2, role: 'teacher' } },
    })
    await expect(auth.tryRestoreSession()).resolves.toBe(true)
    expect(auth.user).toEqual({ id: 2, role: 'teacher' })
    expect(auth.accessToken).toBe('tok-user2-v1')
    expect(channel).toBeDefined()

    // Peer refresh broadcast for user 2 must still be applied (not blocked by stale restoreGeneration)
    channel.onmessage({ data: { type: 'refreshed', accessToken: 'tok-user2-v2', user: { id: 2, role: 'teacher' } } })
    expect(auth.accessToken).toBe('tok-user2-v2')

    // Broadcast for old user 1 is ignored
    channel.onmessage({ data: { type: 'refreshed', accessToken: 'tok-user1', user: { id: 1, role: 'student' } } })
    expect(auth.accessToken).toBe('tok-user2-v2')

    // After logout, broadcasts for user 2 do not resurrect session
    await auth.logout()
    channel.onmessage({ data: { type: 'refreshed', accessToken: 'tok-user2-v3', user: { id: 2, role: 'teacher' } } })
    expect(auth.accessToken).toBe('')
  })

  it('deduplicates concurrent tryRestoreSession() calls into one refresh request', async () => {
    let resolveRefresh
    apiMocks.auth.refresh.mockImplementation(() => new Promise((resolve) => { resolveRefresh = resolve }))
    const auth = useAuthStore()

    const p1 = auth.tryRestoreSession()
    const p2 = auth.tryRestoreSession()

    expect(apiMocks.auth.refresh).toHaveBeenCalledTimes(1)
    resolveRefresh({ data: { access_token: 'tok-1', user: { id: 10, role: 'student' } } })

    const [r1, r2] = await Promise.all([p1, p2])
    expect(r1).toBe(true)
    expect(r2).toBe(true)
    expect(auth.accessToken).toBe('tok-1')
  })
})

describe('UI-27: UserEditView leave guard after successful create/update', () => {
  async function mountUserEditWithRouter(initialPath) {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/admin/users', component: { template: '<div class="users-list">list</div>' } },
        { path: '/admin/users/:id/edit', component: UserEditView },
        { path: '/admin/academics', component: { template: '<div />' } },
        { path: '/admin/offerings', component: { template: '<div />' } },
        { path: '/admin/account-security', component: { template: '<div />' } },
      ],
    })
    installLeaveGuard(router)
    await router.push(initialPath)
    await router.isReady()

    const Host = defineComponent({
      template: '<RouterView />',
    })
    const wrapper = mount(Host, {
      global: {
        plugins: [router, createPinia()],
        stubs: {
          AppLayout: { template: '<div><slot /></div>' },
          AppIcon: true,
          Teleport: true,
          CredentialExportPanel: true,
        },
      },
    })
    await flushPromises()
    return { wrapper, router }
  }

  beforeEach(() => {
    apiMocks.administrative.listClasses.mockResolvedValue({ data: { items: [], total: 0 } })
  })

  it('navigates cleanly to /admin/users after creating a teacher without popping leave guard', async () => {
    apiMocks.users.create.mockResolvedValueOnce({
      data: { id: 51, username: 'teacher_li', real_name: '李老师', role: 'teacher', status: 'active' },
    })
    const { wrapper, router } = await mountUserEditWithRouter('/admin/users/new/edit')
    const guard = useLeaveGuard()

    await wrapper.get('#user-role').trigger('click')
    await wrapper.findAll('[role="option"]').find(o => o.text().trim() === '教师').trigger('click')
    await wrapper.get('#user-real_name').setValue('  李老师  ')
    await wrapper.get('#user-username').setValue('  teacher_li  ')
    await wrapper.get('#user-password').setValue('TempSecret123!')
    await wrapper.get('.form-card').trigger('submit')
    await flushPromises()

    expect(guard.state.open).toBe(false)
    expect(router.currentRoute.value.path).toBe('/admin/users')
  })

  it('syncs trimmed fields on student create and existing user update so leave guard does not block', async () => {
    apiMocks.users.create.mockResolvedValueOnce({
      data: { id: 88, username: '20260088', student_no: '20260088', real_name: '新学生', department: '计科院', role: 'student', status: 'active' },
    })
    apiMocks.users.get.mockResolvedValue({
      data: { id: 88, username: '20260088', student_no: '20260088', real_name: '新学生', department: '计科院', role: 'student', status: 'active' },
    })
    const { wrapper, router } = await mountUserEditWithRouter('/admin/users/new/edit')
    const guard = useLeaveGuard()

    await wrapper.get('#user-real_name').setValue('  新学生  ')
    await wrapper.get('#user-student_no').setValue('  20260088  ')
    await wrapper.get('#user-department').setValue('  计科院  ')
    await wrapper.get('.form-card').trigger('submit')
    await flushPromises()

    expect(guard.state.open).toBe(false)
    expect(router.currentRoute.value.path).toBe('/admin/users/88/edit')

    // Normalize the changed field before sending it and use the acknowledged record.
    apiMocks.users.update.mockResolvedValueOnce({
      data: { id: 88, username: '20260088', student_no: '20260088', real_name: '新学生', department: '软件学院', role: 'student', status: 'active' },
    })
    await wrapper.get('#user-department').setValue('  软件学院  ')
    await wrapper.get('.form-card').trigger('submit')
    await flushPromises()

    expect(apiMocks.users.update).toHaveBeenCalledExactlyOnceWith(88, { department: '软件学院', reason: null })
    expect(guard.state.open).toBe(false)
    expect(router.currentRoute.value.path).toBe('/admin/users')
  })
})

describe('UI-28 / UI-29 / UI-45: environment panels and AcademicTermsPanel', () => {
  beforeEach(() => {
    apiMocks.environments.getEditorOptions.mockResolvedValue({
      data: { python_versions: ['3.11', '3.12'], default_python_version: '3.12', default_memory_mb: 256 },
    })
    apiMocks.environments.getBuildReadiness.mockResolvedValue({ data: { ready: true, checks: {} } })
  })

  it('UI-28 & UI-45: EnvironmentEditorPanel fetches fresh revision on conflict reapply and emits refresh on save/build/retry/poll completion', async () => {
    vi.useFakeTimers()
    const base = makeEnvProfile()
    apiMocks.environments.getProfile.mockResolvedValue({ data: JSON.parse(JSON.stringify(base)) })

    const wrapper = mount(EnvironmentEditorPanel, {
      props: { profiles: [base] },
      global: { plugins: [createPinia()], stubs: { teleport: true } },
    })
    await flushPromises()

    // Trigger 409 conflict on save
    await wrapper.get('#v2-python-name').setValue('scipy')
    await wrapper.get('.add-row .btn-ghost').trigger('click')
    apiMocks.environments.saveDraft.mockRejectedValueOnce({
      response: { status: 409, data: { detail: { code: 'DRAFT_REVISION_CONFLICT', message: '版本冲突' } } },
    })
    await wrapper.findAll('button').find(b => b.text().trim() === '保存草稿').trigger('click')
    await flushPromises()
    expect(wrapper.find('.conflict-box').exists()).toBe(true)

    // Reapply fetches latest revision=4 via getDraft and saves with revision=4
    apiMocks.environments.getDraft.mockResolvedValueOnce({
      data: { ...base.draft, revision: 4 },
    })
    apiMocks.environments.saveDraft.mockResolvedValueOnce({
      data: {
        ...base.draft,
        revision: 5,
        requested_spec: { schema_version: 1, python_packages: [{ name: 'scipy', version: null, import_names: [] }], system_packages: [] },
      },
    })
    await wrapper.findAll('.conflict-actions button').find(b => b.text().includes('重新应用')).trigger('click')
    await flushPromises()

    expect(apiMocks.environments.getDraft).toHaveBeenCalledWith(1)
    expect(apiMocks.environments.saveDraft).toHaveBeenLastCalledWith(1, expect.objectContaining({ revision: 4 }))
    expect(wrapper.emitted('refresh')?.length).toBeGreaterThanOrEqual(1)

    // Build emits refresh, and polling transition building -> ready emits refresh again
    const buildingProfile = makeEnvProfile({
      draft: {
        ...base.draft,
        revision: 5,
        state: 'building',
        requested_spec: { schema_version: 1, python_packages: [{ name: 'scipy', version: null, import_names: [] }], system_packages: [] },
        capabilities: { ...base.draft.capabilities, can_build: false },
      },
    })
    const readyProfile = makeEnvProfile({
      draft: {
        ...buildingProfile.draft,
        state: 'ready',
        candidate_version_id: 2,
        capabilities: { ...buildingProfile.draft.capabilities, can_publish: true },
      },
    })
    apiMocks.environments.buildDraft.mockResolvedValueOnce({ data: { id: 99 } })
    apiMocks.environments.getProfile
      .mockResolvedValueOnce({ data: buildingProfile })
      .mockResolvedValueOnce({ data: readyProfile })

    const beforeBuildRefresh = wrapper.emitted('refresh')?.length || 0
    await wrapper.findAll('button').find(b => b.text().trim() === '构建并解析').trigger('click')
    await flushPromises()
    expect(wrapper.emitted('refresh').length).toBe(beforeBuildRefresh + 1)

    // Poll completes building -> ready and emits refresh
    await vi.advanceTimersByTimeAsync(2600)
    await flushPromises()
    expect(wrapper.emitted('refresh').length).toBe(beforeBuildRefresh + 2)

    // Retry failed build also emits refresh
    const failedProfile = makeEnvProfile({
      draft: {
        ...base.draft,
        candidate_version_id: 2,
        state: 'failed',
        capabilities: { ...base.draft.capabilities, can_build: false, can_retry: true },
      },
      recent_build: {
        id: 77,
        status: 'failed',
        phase: 'done',
        attempt_number: 1,
        error_code: 'BUILD_FAILED',
        capabilities: { can_retry: true },
      },
    })
    apiMocks.environments.getProfile
      .mockResolvedValueOnce({ data: failedProfile })
      .mockResolvedValueOnce({ data: buildingProfile })
    apiMocks.environments.retryBuild.mockResolvedValueOnce({ data: { id: 78 } })
    const retryWrapper = mount(EnvironmentEditorPanel, {
      props: { profiles: [failedProfile] },
      global: { plugins: [createPinia()], stubs: { teleport: true } },
    })
    await flushPromises()
    await retryWrapper.findAll('button').find(b => b.text().includes('重试')).trigger('click')
    await flushPromises()
    expect(apiMocks.environments.retryBuild).toHaveBeenCalledWith(77)
    expect(retryWrapper.emitted('refresh')?.length).toBe(1)
  })

  it('UI-29 & UI-45: BuildTaskPanel hides retry on succeeded/historical rows even with stale capability and formats timestamps with formatDateTime', async () => {
    const naiveUtc = '2026-06-15T08:30:45'
    apiMocks.environments.listBuilds.mockResolvedValueOnce({
      data: [
        {
          id: 10,
          environment_version_id: 1,
          status: 'succeeded',
          attempt_number: 1,
          started_at: naiveUtc,
          finished_at: '2026-06-15T08:35:00',
          capabilities: { can_retry: true },
        },
        {
          id: 11,
          environment_version_id: 2,
          status: 'failed',
          attempt_number: 1,
          started_at: naiveUtc,
          finished_at: null,
          capabilities: { can_retry: false },
        },
        {
          id: 12,
          environment_version_id: 3,
          status: 'timed_out',
          attempt_number: 2,
          started_at: naiveUtc,
          finished_at: null,
          capabilities: { can_retry: true },
        },
      ],
    })

    const wrapper = mount(BuildTaskPanel, {
      global: { plugins: [createPinia()], stubs: { teleport: true } },
    })
    await flushPromises()

    const rows = wrapper.findAll('tbody tr')
    expect(rows).toHaveLength(3)
    expect(rows[0].find('.retry-btn').exists()).toBe(false)
    expect(rows[1].find('.retry-btn').exists()).toBe(false)
    expect(rows[2].find('.retry-btn').exists()).toBe(true)
    expect(rows[0].find('.time-cell').text()).toContain(formatDateTime(naiveUtc, { seconds: true }))
  })

  it('UI-45: AcademicTermsPanel force-reloads adminContext after term mutation', async () => {
    const initialTerms = [
      { id: 1, code: '2026-SPRING', name: '2026 春季', start_date: '2026-02-01', end_date: '2026-07-01', status: 'active' },
    ]
    const updatedTerms = [
      { id: 1, code: '2026-SPRING', name: '2026 春季', start_date: '2026-02-01', end_date: '2026-07-01', status: 'closed' },
      { id: 2, code: '2026-FALL', name: '2026 秋季', start_date: '2026-09-01', end_date: '2027-01-30', status: 'active' },
    ]
    apiMocks.academics.listTerms.mockResolvedValue({ data: { items: initialTerms, total: 1 } })
    const adminCtx = useAdminContext()
    await adminCtx.load()
    expect(adminCtx.currentTermName.value).toBe('2026 春季')

    apiMocks.academics.closeTerm.mockResolvedValueOnce({ data: updatedTerms[0] })
    const wrapper = mount(AcademicTermsPanel, {
      attachTo: document.body,
      global: { stubs: { AppIcon: true, RouterLink: true } },
    })
    await flushPromises()

    apiMocks.academics.listTerms.mockResolvedValue({ data: { items: updatedTerms, total: 2 } })
    await wrapper.findAll('button').find(b => b.text().trim() === '关闭学期').trigger('click')
    await flushPromises()
    const dialog = document.body.querySelector('[role="dialog"]')
    dialog.querySelector('form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await flushPromises()

    expect(apiMocks.academics.closeTerm).toHaveBeenCalledWith(1)
    expect(adminCtx.currentTermName.value).toBe('2026 秋季')
  })
})

describe('UI-30 / UI-32: ProfileView & TeacherAccountPage', () => {
  it('UI-30: ProfileView preserves student administrative_class when PATCH returns UserRead without it', async () => {
    const auth = useAuthStore()
    auth.setUser({ id: 9, role: 'student', real_name: '陈同学' })
    auth.setAccessToken('tok')

    const fullProfile = {
      id: 9,
      real_name: '陈同学',
      username: '20260001',
      student_no: '20260001',
      department: '计算机学院',
      role: 'student',
      status: 'active',
      nickname: '小陈',
      administrative_class: { id: 2, name: '计算机一班', entry_year: 2024, major: { name: '计算机专业' } },
      classes: [{ id: 2, name: '计算机一班' }],
    }
    apiMocks.account.profile.mockResolvedValueOnce({ data: fullProfile })
    // Backend PATCH omits administrative_class and classes
    apiMocks.account.updateProfile.mockResolvedValueOnce({
      data: {
        id: 9,
        real_name: '陈同学',
        username: '20260001',
        student_no: '20260001',
        department: '计算机学院',
        role: 'student',
        status: 'active',
        nickname: '小陈新',
      },
    })

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/account/profile', component: ProfileView }],
    })
    await router.push('/account/profile')
    await router.isReady()

    const wrapper = mount(ProfileView, {
      global: {
        plugins: [router],
        stubs: { AppLayout: { template: '<div><slot /></div>' }, PasswordForm: true },
      },
    })
    await flushPromises()

    await wrapper.get('#profile-nickname').setValue('小陈新')
    await wrapper.get('form.profile-form').trigger('submit')
    await flushPromises()

    expect(wrapper.text()).toContain('计算机专业')
    expect(wrapper.text()).toContain('2024级')
    expect(wrapper.text()).toContain('计算机一班')
    expect(wrapper.text()).not.toContain('尚未分配')
    expect(wrapper.text()).not.toContain('尚未分班')
  })

  it('UI-32: TeacherAccountPage syncs trimmed nickname and blocks Leave Guard navigation when save fails', async () => {
    const auth = useAuthStore()
    auth.setUser({ id: 3, role: 'teacher', real_name: '王老师' })
    auth.setAccessToken('tok')

    apiMocks.account.profile.mockResolvedValueOnce({
      data: { id: 3, real_name: '王老师', username: 't_wang', department: '数学系', role: 'teacher', nickname: '老王' },
    })

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/account/profile', component: TeacherAccountPage },
        { path: '/teacher/dashboard', component: { template: '<div>dash</div>' } },
      ],
    })
    installLeaveGuard(router)
    await router.push('/account/profile')
    await router.isReady()

    const Host = defineComponent({ template: '<RouterView />' })
    const wrapper = mount(Host, {
      global: { plugins: [router], stubs: { PasswordForm: true } },
    })
    await flushPromises()

    // Save trimmed nickname -> input syncs and is no longer dirty
    apiMocks.account.updateProfile.mockResolvedValueOnce({
      data: { id: 3, real_name: '王老师', username: 't_wang', department: '数学系', role: 'teacher', nickname: '王教授' },
    })
    await wrapper.get('#teacher-nickname').setValue('  王教授  ')
    await wrapper.get('form.teacher-profile-form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('#teacher-nickname').element.value).toBe('王教授')
    expect(hasDirtyDrafts()).toBe(false)

    // Edit again and fail save during Leave Guard "保存后离开"
    apiMocks.account.updateProfile.mockRejectedValueOnce({
      response: { data: { detail: { message: '昵称保存失败' } } },
    })
    await wrapper.get('#teacher-nickname').setValue('未保存的新昵称')
    await router.push('/teacher/dashboard')
    await flushPromises()

    const guard = useLeaveGuard()
    expect(guard.state.open).toBe(true)
    expect(router.currentRoute.value.path).toBe('/account/profile')

    await saveDirtyAndLeave()
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/account/profile')
    expect(guard.state.open).toBe(true)
    expect(guard.state.error).toContain('昵称保存失败')
  })
})

describe('UI-31 / UI-44: BatchDetailView & AccountOperationsView', () => {
  it('UI-31 & UI-44: Teacher BatchDetailView handles expired preview with stale notice/re-preview, suppresses auto-open, and resets reupload input on error', async () => {
    const auth = useAuthStore()
    auth.setUser({ id: 7, role: 'teacher', real_name: '张老师' })
    auth.setAccessToken('tok')

    const expiredReset = {
      id: 'batch-exp-1',
      actor_id: 7,
      kind: 'password_reset',
      status: 'preview',
      expires_at: '2020-01-01T00:00:00Z',
      total: 3,
      preview_digest: 'd1',
      scope: { administrative_class_id: 5 },
      summary: { selected: 3, eligible: 3, skipped: 0, errors: 0 },
      items: [],
    }
    apiMocks.account.batch.mockResolvedValueOnce({ data: expiredReset })

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/teacher/batches/:id', component: BatchDetailView },
        { path: '/teacher/accounts', component: { template: '<div />' } },
      ],
    })
    await router.push('/teacher/batches/batch-exp-1')
    await router.isReady()

    const wrapper = mount(BatchDetailView, {
      global: {
        plugins: [router],
        stubs: { AppLayout: { template: '<div><slot /></div>' }, Teleport: true },
      },
    })
    await flushPromises()

    expect(wrapper.find('.batch-stale-banner').exists()).toBe(true)
    expect(wrapper.text()).toContain('重新预检')
    expect(wrapper.find('.ta-dialog').exists()).toBe(false)
    expect(wrapper.find('.batch-confirm-form').exists()).toBe(false)

    // Reupload failure still clears input.value in finally
    apiMocks.account.previewResetFile.mockRejectedValueOnce(new Error('network error'))
    const input = wrapper.get('input[aria-label="重新上传名单文件"]')
    let storedValue = 'C:\\fakepath\\retry.xlsx'
    Object.defineProperty(input.element, 'value', {
      configurable: true,
      get: () => storedValue,
      set: (v) => { storedValue = v },
    })
    Object.defineProperty(input.element, 'files', {
      configurable: true,
      value: [new File(['x'], 'retry.xlsx')],
    })
    await input.trigger('change')
    await flushPromises()
    expect(storedValue).toBe('')
  })

  it('UI-44: Teacher AccountOperationsView formats naive UTC timestamps via formatDateTime and clears teacher file inputs on kind/mode switch', async () => {
    const auth = useAuthStore()
    auth.setUser({ id: 7, role: 'teacher', real_name: '张老师' })
    auth.setAccessToken('tok')

    const naiveUtc = '2026-11-02T01:05:00'
    apiMocks.administrative.listClasses.mockResolvedValue({ data: { items: [], total: 0 } })
    apiMocks.offerings.options.mockResolvedValue({ data: { items: [] } })
    apiMocks.account.batches.mockResolvedValue({
      data: {
        items: [{ id: 'b1', kind: 'administrative_students', status: 'succeeded', created_at: naiveUtc }],
        total: 1,
      },
    })
    apiMocks.account.audit.mockResolvedValue({ data: { items: [], total: 0 } })

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/teacher/accounts', component: AccountOperationsView },
        { path: '/teacher/batches/:id', component: { template: '<div />' } },
      ],
    })
    await router.push('/teacher/accounts?tab=batches')
    await router.isReady()

    const wrapper = mount(AccountOperationsView, {
      global: {
        plugins: [router],
        stubs: { AppLayout: { template: '<div><slot /></div>' }, Teleport: true },
      },
    })
    await flushPromises()

    expect(wrapper.text()).toContain(formatDateTime(naiveUtc))

    // Teacher import file input value is cleared when kind changes
    const importPanel = wrapper.findAll('.account-panel--operation')[0]
    const importFileInput = importPanel.get('input[type="file"]')
    let importVal = 'C:\\fakepath\\students.xlsx'
    Object.defineProperty(importFileInput.element, 'value', {
      configurable: true,
      get: () => importVal,
      set: (v) => { importVal = v },
    })
    await importPanel.get('select').setValue('administrative_class_students')
    await flushPromises()
    expect(importVal).toBe('')

    // Teacher reset file input value is cleared when resetMode switches
    const resetPanel = wrapper.findAll('.account-panel--operation')[1]
    await resetPanel.get('select').setValue('filter')
    await flushPromises()
    const resetFileInput = resetPanel.get('input[type="file"]')
    let resetVal = 'C:\\fakepath\\reset.xlsx'
    Object.defineProperty(resetFileInput.element, 'value', {
      configurable: true,
      get: () => resetVal,
      set: (v) => { resetVal = v },
    })
    await resetPanel.get('input[type="radio"][value="query"]').setValue(true)
    await flushPromises()
    expect(resetVal).toBe('')
  })
})

describe('UI-46: PracticeSettingsView and PracticeUsageView pass valid AppLayout contentMode', () => {
  it('validates contentMode props without Vue runtime warnings', async () => {
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
    apiMocks.practice.getSettings.mockResolvedValue({
      data: {
        grading_mode: 'deterministic',
        daily_submission_cap_per_student: 20,
        daily_ai_budget_tokens: 100000,
        daily_ai_budget_amount: 10,
        max_concurrent_practice_jobs: 4,
      },
    })
    apiMocks.practice.getAiPreflight.mockResolvedValue({ data: { ready: true, problems: [] } })
    apiMocks.practice.getUsage.mockResolvedValue({
      data: { date: '2026-12-13', submissions_today: 0, queue: { queued: 0, running: 0, max_concurrent: 4 }, daily: [] },
    })

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/admin/practice/settings', component: PracticeSettingsView },
        { path: '/admin/practice/usage', component: PracticeUsageView },
      ],
    })
    await router.push('/admin/practice/settings')
    await router.isReady()

    const auth = useAuthStore()
    auth.setUser({ id: 1, role: 'admin' })
    auth.setAccessToken('tok')

    const settingsWrapper = mount(defineComponent({ template: '<RouterView />' }), {
      global: {
        plugins: [router],
        stubs: { AdminLayout: { template: '<div class="admin-layout"><slot /></div>' } },
      },
    })
    await flushPromises()
    expect(settingsWrapper.findComponent(AppLayout).props('contentMode')).toBe('form')

    await router.push('/admin/practice/usage')
    await flushPromises()
    expect(settingsWrapper.findComponent(AppLayout).props('contentMode')).toBe('list')

    const invalidPropWarns = warnSpy.mock.calls.filter(args => String(args[0]).includes('Invalid prop: custom validator check failed for prop "contentMode"'))
    expect(invalidPropWarns).toHaveLength(0)
    warnSpy.mockRestore()
  })
})
