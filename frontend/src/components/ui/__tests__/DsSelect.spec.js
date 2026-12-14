import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import DsSelect from '../DsSelect.vue'

function mountSelect(props = {}) {
  return mount(DsSelect, {
    attachTo: document.body,
    props: { modelValue: 'warning', 'aria-label': '级别', ...props },
    slots: {
      default: '<option value="all">全部</option><option value="warning">警告</option><option value="error" disabled>错误（禁用）</option>',
    },
  })
}

describe('DsSelect', () => {
  it('在页面浮层中渲染选项并选择后恢复触发器焦点', async () => {
    const wrapper = mountSelect()
    await flushPromises()
    const trigger = wrapper.get('.ds-select-trigger')
    await trigger.trigger('click')
    const options = [...document.body.querySelectorAll('.ds-select-menu [role="option"]')]
    expect(options).toHaveLength(3)
    expect(options[1].getAttribute('aria-selected')).toBe('true')
    options[0].click()
    await flushPromises()
    expect(wrapper.emitted('update:modelValue')[0]).toEqual(['all'])
    expect(document.activeElement).toBe(trigger.element)
    wrapper.unmount()
  })

  it('支持方向键、Escape 和禁用选项', async () => {
    const wrapper = mountSelect()
    await flushPromises()
    const trigger = wrapper.get('.ds-select-trigger')
    await trigger.trigger('keydown', { key: 'ArrowDown' })
    await flushPromises()
    expect(document.activeElement?.textContent).toContain('警告')
    await document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }))
    await flushPromises()
    expect(document.activeElement?.textContent).toContain('全部')
    document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await flushPromises()
    expect(document.body.querySelector('.ds-select-menu')).toBeNull()
    expect(document.activeElement).toBe(trigger.element)
    wrapper.unmount()
  })

  it('保留原生表单值、必填和禁用语义', async () => {
    const wrapper = mountSelect({ required: true, name: 'level', disabled: true })
    await flushPromises()
    const native = wrapper.get('select')
    expect(native.element.value).toBe('warning')
    expect(native.attributes('required')).toBeDefined()
    expect(native.attributes('disabled')).toBeDefined()
    expect(wrapper.get('.ds-select-trigger').attributes('disabled')).toBeDefined()
    wrapper.unmount()
  })
})

describe('DsSelect 键盘与动态选项', () => {
  async function open(ctx, props = {}, key = 'ArrowDown') {
    const wrapper = mount(DsSelect, {
      attachTo: document.body,
      props: { modelValue: '', 'aria-label': '计入总评', ...props },
      slots: { default: `
        <option value="" disabled>请选择分类</option>
        <option value="regular">平时</option>
        <option value="midterm" disabled>期中</option>
        <option value="final">期末</option>
        <option value="old" disabled>历史</option>` },
    })
    ctx.onTestFinished(() => wrapper.unmount())
    await flushPromises()
    const trigger = wrapper.get('.ds-select-trigger')
    trigger.element.focus()
    await trigger.trigger('keydown', { key })
    await flushPromises()
    return wrapper
  }

  async function press(key) {
    document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }))
    await flushPromises()
  }

  it('禁用占位符不能抢走焦点，箭头跳过禁用项，回车提交当前分类', async ctx => {
    const wrapper = await open(ctx)
    expect(document.activeElement.textContent).toContain('平时')
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    await press('ArrowDown')
    expect(document.activeElement.textContent).toContain('期末')
    await press('Enter')
    expect(wrapper.emitted('update:modelValue')).toEqual([['final']])
    expect(document.activeElement).toBe(wrapper.get('.ds-select-trigger').element)
  })

  it('从禁用历史值向上展开时聚焦末个可用项，不擅自更改值', async ctx => {
    const wrapper = await open(ctx, { modelValue: 'old' }, 'ArrowUp')
    expect(document.activeElement.textContent).toContain('期末')
    expect(wrapper.get('select').element.value).toBe('old')
    await press('Escape')
    expect(document.querySelector('.ds-select-menu')).toBeNull()
    expect(wrapper.emitted('change')).toBeUndefined()
  })

  it('Home 和 End 定位首尾可用项而非禁用占位符', async ctx => {
    await open(ctx, { modelValue: 'regular' })
    await press('End')
    expect(document.activeElement.textContent).toContain('期末')
    await press('Home')
    expect(document.activeElement.textContent).toContain('平时')
  })

  it('表单禁用后浮层关闭，不能继续更改值', async ctx => {
    const wrapper = await open(ctx, { modelValue: 'regular' })
    await wrapper.setProps({ disabled: true })
    document.querySelector('.ds-select-menu [data-index="3"]')?.click()
    expect(wrapper.emitted('change')).toBeUndefined()
    expect(document.querySelector('.ds-select-menu')).toBeNull()
  })

  it('浮层打开时选项刷新，焦点跟随有效选项，全部禁用后退回触发器', async ctx => {
    const wrapper = await open(ctx, { modelValue: 'regular' })
    const options = wrapper.get('select').element.options
    options[1].disabled = true
    await flushPromises()
    expect(document.activeElement.textContent).toContain('期末')
    options[3].disabled = true
    await flushPromises()
    expect(document.querySelector('.ds-select-menu')).toBeNull()
    expect(document.activeElement).toBe(wrapper.get('.ds-select-trigger').element)
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
  })

  it('候选全部禁用时不留下无法操作的浮层', async ctx => {
    const wrapper = mount(DsSelect, {
      attachTo: document.body, props: { modelValue: '' },
      slots: { default: '<option disabled value="">暂无可用分类</option>' },
    })
    ctx.onTestFinished(() => wrapper.unmount())
    await flushPromises()
    await wrapper.get('.ds-select-trigger').trigger('click')
    expect(wrapper.get('.ds-select-trigger').attributes('aria-expanded')).toBe('false')
    expect(document.querySelector('.ds-select-menu')).toBeNull()
  })
})
