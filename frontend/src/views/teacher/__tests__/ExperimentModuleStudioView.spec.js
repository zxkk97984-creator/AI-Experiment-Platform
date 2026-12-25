import { describe, expect, it, vi, beforeEach } from 'vitest'
import { mount } from '@vue/test-utils'

const routeState = vi.hoisted(() => ({ path: '/teacher/experiments/12/studio/34', params: { id: '12', lid: '34' }, query: {} }))
vi.mock('vue-router', () => ({ useRoute: () => routeState }))

import ExperimentModuleStudioView from '../ExperimentModuleStudioView.vue'
import StudioView from '../StudioView.vue'

const AppLayoutStub = {
  name: 'AppLayout',
  props: { contentMode: String, hideSidebar: Boolean },
  template: '<div class="layout-stub" :data-mode="contentMode" :data-hide="String(hideSidebar)"><slot /></div>',
}
const StudioEditorStub = {
  name: 'StudioEditor',
  props: ['templateId', 'backTo'],
  template: '<div class="studio-stub" :data-template="templateId" :data-back="typeof backTo === \'string\' ? backTo : JSON.stringify(backTo)" />',
}

function mountView(component) {
  return mount(component, { global: { stubs: { AppLayout: AppLayoutStub, StudioEditor: StudioEditorStub } } })
}

describe('实验/课程 Studio 入口复用与返回路径', () => {
  beforeEach(() => {
    routeState.path = '/teacher/experiments/12/studio/34'
    routeState.params = { id: '12', lid: '34' }
    routeState.query = {}
  })

  it('独立实验 Studio 使用工作区外壳、隐藏通用侧栏并返回实验管理', () => {
    const wrapper = mountView(ExperimentModuleStudioView)
    const layout = wrapper.get('.layout-stub')
    expect(layout.attributes('data-mode')).toBe('workspace')
    expect(layout.attributes('data-hide')).toBe('true')
    const editor = wrapper.getComponent(StudioEditorStub)
    expect(editor.props('templateId')).toBe('34')
    expect(editor.props('backTo')).toBe('/teacher/experiments')
  })

  it('课程 Studio 复用同一编辑器组件，并保留返回课程 Studio 的 backTo', () => {
    routeState.path = '/teacher/courses/5/studio/9'
    routeState.params = { id: '5', lid: '9' }
    const wrapper = mountView(StudioView)
    expect(wrapper.get('.layout-stub').attributes('data-mode')).toBe('workspace')
    const editor = wrapper.getComponent(StudioEditorStub)
    expect(editor.props('templateId')).toBe('9')
    expect(editor.props('backTo')).toBe('/teacher/courses/5/manage')
  })

  it('管理员复用课程 Studio 时保持 /admin 返回点并交给外层布局决定外壳', () => {
    routeState.path = '/admin/courses/5/studio/9'
    routeState.params = { id: '5', lid: '9' }
    const wrapper = mountView(StudioView)
    const editor = wrapper.getComponent(StudioEditorStub)
    expect(editor.props('templateId')).toBe('9')
    expect(editor.props('backTo')).toBe('/admin/courses/5/manage')
    expect(wrapper.get('.layout-stub').attributes('data-mode')).toBe('workspace')
  })

  it('T04：Studio 入口遵守同角色安全的 return_to 参数，保留批改返回上下文并忽略非法地址', () => {
    routeState.path = '/teacher/experiments/12/studio/34'
    routeState.params = { id: '12', lid: '34' }
    routeState.query = { return_to: '/teacher/submissions/3630?return_to=%2Fteacher%2Fsubmissions%2Funified' }
    const modWrapper = mountView(ExperimentModuleStudioView)
    expect(modWrapper.getComponent(StudioEditorStub).props('backTo')).toBe(
      '/teacher/submissions/3630?return_to=%2Fteacher%2Fsubmissions%2Funified',
    )

    routeState.path = '/teacher/courses/5/studio/9'
    routeState.params = { id: '5', lid: '9' }
    routeState.query = { return_to: '/teacher/submissions/3630' }
    const courseWrapper = mountView(StudioView)
    expect(courseWrapper.getComponent(StudioEditorStub).props('backTo')).toBe('/teacher/submissions/3630')

    // 跨角色或外部 URL 被拒绝并回退默认返回地址
    routeState.query = { return_to: 'https://evil.example/teacher/submissions/3630' }
    expect(mountView(StudioView).getComponent(StudioEditorStub).props('backTo')).toBe('/teacher/courses/5/manage')

    routeState.query = { return_to: '/student/experiments/12' }
    expect(mountView(ExperimentModuleStudioView).getComponent(StudioEditorStub).props('backTo')).toBe('/teacher/experiments')
  })
})
