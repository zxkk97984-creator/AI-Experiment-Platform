import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { mount, flushPromises } from '@vue/test-utils'

vi.mock('../../../api/assignments', () => ({ assignmentsAPI: { create: vi.fn() } }))
vi.mock('../../../api/courses', () => ({ coursesAPI: { list: vi.fn() } }))
vi.mock('../../../api/offerings', () => ({ offeringsAPI: { options: vi.fn() } }))
vi.mock('../../../api/environments', () => ({ environmentsAPI: { listAvailable: vi.fn(), getVersionSummary: vi.fn() } }))
vi.mock('../../../stores/app', () => ({ useAppStore: () => ({ showToast: vi.fn() }) }))

import { assignmentsAPI } from '../../../api/assignments.js'
import { coursesAPI } from '../../../api/courses.js'
import { offeringsAPI } from '../../../api/offerings.js'
import { environmentsAPI } from '../../../api/environments.js'
import AssignmentCreateDialog from '../AssignmentCreateDialog.vue'

const LONG_ENV_NAME = '超长运行环境档位名称用于验证省略与箭头可见性'.repeat(5)
const wrappers = []

function mountDialog() {
  const wrapper = mount(AssignmentCreateDialog, {
    attachTo: document.body,
    props: { modelValue: true },
    global: { stubs: { Teleport: true } },
  })
  wrappers.push(wrapper)
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
  coursesAPI.list.mockResolvedValue({ data: { items: [{ id: 1, title: 'Python 与 AI 实验全流程' }], total: 1 } })
  offeringsAPI.options.mockResolvedValue({ data: { items: [
    { id: 5, course_id: 1, status: 'active', term_name: '2026 年秋季学期', class_name: '大数据合班', code: 'DEMO-1' },
  ] } })
  environmentsAPI.listAvailable.mockResolvedValue({ data: [{
    profile_id: 1, environment_version_id: 11, slug: 'long-env', display_name: LONG_ENV_NAME, version_number: 12,
    packages: [
      { pip_name: 'pytest', locked_version: '8.3.4', import_names: ['pytest'] },
      { pip_name: 'scikit-learn', locked_version: '1.5.2', import_names: ['sklearn'] },
      { pip_name: 'very-long-package-name-for-overflow-check', locked_version: '1.0.0', import_names: [] },
    ],
    minimum_memory_mb: 512,
  }] })
  environmentsAPI.getVersionSummary.mockResolvedValue({ data: {} })
  assignmentsAPI.create.mockResolvedValue({ data: { id: 88 } })
})
afterEach(() => {
  for (const wrapper of wrappers.splice(0)) wrapper.unmount()
  document.body.innerHTML = ''
})

describe('C02 布置作业弹窗：两列表单与长文本环境选择不溢出', () => {
  it('截止时间/运行环境为两列独立 grid 子项，环境列带收缩类且使用 DsSelect', async () => {
    const wrapper = mountDialog()
    await flushPromises()
    const grid = wrapper.get('.create-grid-2')
    const columns = [...grid.element.children]
    expect(columns).toHaveLength(2)
    expect(columns[0].classList.contains('ta-field')).toBe(true)
    expect(columns[0].classList.contains('create-field')).toBe(true)
    expect(columns[0].querySelector('#create-assignment-due')).toBeTruthy()
    expect(columns[1].classList.contains('ta-field')).toBe(true)
    expect(columns[1].classList.contains('create-field')).toBe(true)
    expect(columns[1].classList.contains('create-env-field')).toBe(true)

    const envField = wrapper.get('.create-env-field')
    const picker = envField.get('.env-picker')
    // 注意：EnvironmentProfilePicker 把 class="env-picker-select" 透传给了 DsSelect 的原生隐藏 <select>，
    // 可见触发器位于根元素 .ds-select 下；布局约束必须命中 .env-picker .ds-select 而不是仅依赖该 class。
    const select = picker.get('.ds-select')
    expect(select.find('select.env-picker-select').exists()).toBe(true)
    const trigger = select.get('.ds-select-trigger')
    const value = trigger.get('.ds-select-value')
    const chevron = trigger.get('.ds-select-chevron')
    // 长档位名完整存在于状态文本中，由 CSS 截断省略而不是撑开网格/裁掉箭头
    expect(value.text()).toContain(LONG_ENV_NAME)
    expect(value.text()).toContain('v12')
    expect(value.text()).toContain('scikit-learn')
    expect(chevron.exists()).toBe(true)
    expect(chevron.element.tagName.toLowerCase()).toBe('svg')
    // 结构上不写死像素宽度，交给列宽与 100%/min-width:0 约束
    expect(picker.attributes('style')).toBeUndefined()
    expect(select.attributes('style')).toBeUndefined()
    expect(trigger.attributes('style')).toBeUndefined()
    // 选中档位后触发按钮可访问名称/文本仍保留完整环境名（tooltip/辅助技术可读）
    expect(trigger.attributes('aria-label')).toBe('运行环境')
  })

  it('样式契约：两列 grid 子项、.env-picker、DsSelect 与省略/箭头规则齐备', () => {
    const file = join(process.cwd(), 'src', 'components', 'grading', 'AssignmentCreateDialog.vue')
    const source = readFileSync(file, 'utf8')
    const style = source.slice(source.indexOf('<style scoped>'), source.lastIndexOf('</style>'))
    const bodyOf = (selectorRegex) => {
      const match = selectorRegex.exec(style)
      return match ? match[1] : ''
    }
    const hasAll = (body, fragments) => fragments.every((fragment) => body.includes(fragment))

    // 两列表单：grid 列与直接子项都必须可收缩到列宽
    const grid = bodyOf(/\.create-grid-2\s*\{([^}]*)\}/)
    expect(grid).toContain('repeat(2, minmax(0, 1fr))')
    expect(grid).toContain('min-width: 0')
    const gridChildren = bodyOf(/\.create-grid-2\s*>\s*\*\s*\{([^}]*)\}/)
    expect(hasAll(gridChildren, ['min-width: 0', 'width: 100%', 'max-width: 100%'])).toBe(true)
    const field = bodyOf(/\.create-field\s*\{([^}]*)\}/)
    expect(hasAll(field, ['grid-template-columns: minmax(0, 1fr)', 'min-width: 0', 'width: 100%', 'max-width: 100%'])).toBe(true)
    // 弹窗 Teleport 到 #teacher-overlay-root，需自带 box-sizing 约束
    expect(style).toMatch(/\.create-modal :deep\(\*\)[\s\S]*?box-sizing: border-box/)

    // 环境选择器：.env-picker / DsSelect 根 / 触发器都限制在 100% 列宽内
    const picker = bodyOf(/\.create-modal :deep\(\.env-picker\)\s*\{([^}]*)\}/)
    expect(hasAll(picker, ['flex-direction: column', 'width: 100%', 'max-width: 100%', 'min-width: 0'])).toBe(true)
    const selectRule = bodyOf(/\.create-modal :deep\(\.env-picker \.ds-select\),\s*\.create-modal :deep\(\.ds-select\)\s*\{([^}]*)\}/)
    expect(hasAll(selectRule, ['width: 100%', 'max-width: 100%', 'min-width: 0', 'overflow: hidden'])).toBe(true)
    const trigger = bodyOf(/\.create-modal :deep\(\.env-picker \.ds-select-trigger\)\s*\{([^}]*)\}/)
    expect(hasAll(trigger, ['width: 100%', 'max-width: 100%', 'min-width: 0', 'overflow: hidden'])).toBe(true)
    // 选中值单行省略
    const value = bodyOf(/\.create-modal :deep\(\.env-picker \.ds-select-value\)\s*\{([^}]*)\}/)
    expect(hasAll(value, ['flex: 1 1 auto', 'min-width: 0', 'overflow: hidden', 'text-overflow: ellipsis', 'white-space: nowrap'])).toBe(true)
    // 箭头不参与收缩且始终可见
    const chevron = bodyOf(/\.create-modal :deep\(\.env-picker \.ds-select-chevron\)\s*\{([^}]*)\}/)
    expect(hasAll(chevron, ['flex: 0 0 auto', 'min-width: 16px', 'visibility: visible', 'opacity: 1'])).toBe(true)
    // 截止时间字段在窄列中同样可收缩
    const dateControl = bodyOf(/\.create-modal :deep\(\.ta-date-control input\)\s*\{([^}]*)\}/)
    expect(hasAll(dateControl, ['flex: 1 1 0', 'min-width: 0', 'max-width: 100%'])).toBe(true)
    // 窄屏回落为单列时也使用 minmax(0,1fr)
    expect(style).toContain('grid-template-columns: minmax(0, 1fr);')
  })
})
