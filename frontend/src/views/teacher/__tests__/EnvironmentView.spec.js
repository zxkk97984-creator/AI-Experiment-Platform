import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

vi.mock('../../../api/environments.js', () => ({
  environmentsAPI: { listAvailable: vi.fn() },
}))

import { environmentsAPI } from '../../../api/environments.js'
import EnvironmentView from '../EnvironmentView.vue'

const AVAILABLE_OPTIONS = [
  {
    profile_id: 1,
    environment_version_id: 11,
    slug: 'ai-ml',
    display_name: '机器学习标准环境',
    description: '包含常用数据科学与机器学习预装库',
    version_number: 2,
    python_version: '3.11.9',
    minimum_memory_mb: 1024,
    read_only: true,
    installed: true,
    availability: 'available',
    capabilities: ['PIL', 'numpy', 'sklearn'],
    packages_status: 'provided',
    metadata_complete: true,
    missing_fields: [],
    effective_scope: 'teacher_selectable',
    packages: [
      { pip_name: 'scikit-learn', locked_version: '1.5.2', import_names: ['sklearn'] },
      { pip_name: 'Pillow', locked_version: '10.4.0', import_names: ['PIL'] },
      { pip_name: 'numpy', locked_version: '1.26.4', import_names: ['numpy'] },
    ],
    system_packages: [],
  },
  {
    profile_id: 2,
    environment_version_id: 22,
    slug: 'legacy-cv',
    display_name: '计算机视觉历史版本',
    description: '仅供历史绑定任务使用',
    version_number: 1,
    python_version: '3.10.14',
    minimum_memory_mb: 2048,
    read_only: true,
    installed: false,
    availability: 'not_installed',
    capabilities: [],
    packages_status: 'provided',
    metadata_complete: false,
    missing_fields: ['image'],
    effective_scope: 'bound_history',
    packages: [
      { pip_name: 'opencv-python-headless', locked_version: '4.10.0.84', import_names: ['cv2'] },
    ],
    system_packages: [],
  },
]

function mountPage() {
  return mount(EnvironmentView, {
    global: {
      stubs: {
        AppLayout: { template: '<main><slot /></main>' },
        AppIcon: true,
      },
    },
  })
}

describe('教师运行环境页 EnvironmentView', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    environmentsAPI.listAvailable.mockResolvedValue({ data: AVAILABLE_OPTIONS })
  })

  it('按真实 API 契约 import_names 检索并展示预装包，支持 pip 包名/import 名/版本号搜索', async () => {
    const wrapper = mountPage()
    await flushPromises()

    const badges = wrapper.findAll('.package-list .ta-badge').map(node => node.text())
    expect(badges.some(text => text.includes('scikit-learn') && text.includes('sklearn'))).toBe(true)
    expect(badges.some(text => text.includes('Pillow') && text.includes('PIL'))).toBe(true)

    const search = wrapper.get('input[type="search"]')
    await search.setValue('sklearn')
    const matched = wrapper.findAll('.package-list .ta-badge').map(node => node.text())
    expect(matched).toHaveLength(1)
    expect(matched[0]).toContain('scikit-learn')
    expect(matched[0]).toContain('sklearn')
    expect(matched[0]).toContain('1.5.2')
    expect(wrapper.text()).not.toContain('没有匹配的预装包')

    await search.setValue('pil')
    expect(wrapper.findAll('.package-list .ta-badge')).toHaveLength(1)
    expect(wrapper.find('.package-list .ta-badge').text()).toContain('Pillow')

    await search.setValue('1.26.4')
    expect(wrapper.findAll('.package-list .ta-badge')).toHaveLength(1)
    expect(wrapper.find('.package-list .ta-badge').text()).toContain('numpy')

    await search.setValue('nonexistent-pkg')
    expect(wrapper.findAll('.package-list .ta-badge')).toHaveLength(0)
    expect(wrapper.text()).toContain('没有匹配的预装包')
    wrapper.unmount()
  })

  it('生效范围映射为中文文案且不裸露英文枚举，切换环境后正确展示历史绑定与未预装状态', async () => {
    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.text()).toContain('新建任务可选当前版本')
    expect(wrapper.text()).not.toContain('teacher_selectable')

    await wrapper.get('input[type="search"]').setValue('sklearn')
    const rows = wrapper.findAll('.env-table tbody tr')
    expect(rows).toHaveLength(2)
    expect(rows[1].text()).toContain('未预装')

    await rows[1].get('button').trigger('click')
    expect(wrapper.get('input[type="search"]').element.value).toBe('')
    expect(wrapper.text()).toContain('仅已绑定历史任务使用')
    expect(wrapper.text()).not.toContain('bound_history')
    expect(wrapper.find('.package-list .ta-badge').text()).toContain('cv2')
    wrapper.unmount()
  })
})
