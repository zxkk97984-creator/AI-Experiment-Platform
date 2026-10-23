import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import SafeHtml from '../SafeHtml.vue'

describe('SafeHtml', () => {
  it('移除脚本、事件属性与 javascript: 链接后渲染正文', () => {
    const wrapper = mount(SafeHtml, { props: { html:
      '<p onclick="alert(1)">正文<script>alert(2)</script><img src="x" onerror="alert(3)"><a href="javascript:alert(4)">点我</a></p>' } })
    expect(wrapper.html()).not.toContain('<script')
    expect(wrapper.html()).not.toContain('onclick')
    expect(wrapper.html()).not.toContain('onerror')
    expect(wrapper.html()).not.toContain('javascript:')
    expect(wrapper.text()).toContain('正文')
    expect(wrapper.text()).toContain('点我')
  })

  it('target=_blank 自动补 noopener noreferrer', () => {
    const wrapper = mount(SafeHtml, { props: { html:
      '<a href="https://example.com" target="_blank">外链</a>' } })
    const link = wrapper.get('a')
    expect(link.attributes('target')).toBe('_blank')
    expect(link.attributes('rel').split(/\s+/)).toEqual(['noopener', 'noreferrer'])
  })

  it('保留允许的标签与 class，并透传调用方属性', () => {
    const wrapper = mount(SafeHtml, {
      props: { html: '<strong class="hl">重点</strong>', tag: 'p' },
      attrs: { class: 'body', 'data-kind': 'preview' },
    })
    expect(wrapper.element.tagName).toBe('P')
    expect(wrapper.classes()).toContain('body')
    expect(wrapper.attributes('data-kind')).toBe('preview')
    expect(wrapper.get('strong').classes()).toContain('hl')
  })
})
