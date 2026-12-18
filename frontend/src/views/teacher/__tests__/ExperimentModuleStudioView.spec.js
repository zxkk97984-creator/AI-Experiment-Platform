import { describe, expect, it, vi, beforeEach } from 'vitest'
import { mount } from '@vue/test-utils'

const routeState = vi.hoisted(() => ({ path: '/teacher/experiments/12/studio/34', params: { id: '12', lid: '34' } }))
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
})
