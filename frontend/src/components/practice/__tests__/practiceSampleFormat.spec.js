// S03 公开样例展示层解码器测试：覆盖全部类型化协议值、嵌套结构、边界集合、特殊字符与普通文本透传。
import { describe, expect, it } from 'vitest'
import {
  formatSampleInput,
  formatSampleOutput,
  formatTypedValue,
  isTypedValue,
} from '../practiceSampleFormat.js'

describe('practiceSampleFormat（S03 类型化样例解码）', () => {
  it('正确解码题目 832 的公开样例且不修改原始对象', () => {
    const rawCase = {
      id: 'p1',
      input: {
        t: 'tuple',
        v: [
          {
            t: 'list',
            v: [{ t: 'int', v: 1 }, { t: 'int', v: 2 }, { t: 'int', v: 3 }],
          },
        ],
      },
      expected: { t: 'int', v: 3 },
    }
    const snapshot = JSON.stringify(rawCase)
    expect(formatSampleInput(rawCase.input)).toBe('[1, 2, 3]')
    expect(formatSampleOutput(rawCase.expected)).toBe('3')
    expect(JSON.stringify(rawCase)).toBe(snapshot)
  })

  it('多参数、零参数及单参数单元素元组输入均清晰展示', () => {
    expect(formatSampleInput({
      t: 'tuple',
      v: [{ t: 'int', v: 12 }, { t: 'int', v: 18 }],
    })).toBe('12, 18')

    expect(formatSampleInput({ t: 'tuple', v: [] })).toBe('()')

    // 单参数本身是一个 1 元素元组：解开外层参数元组后保留 (42,)
    expect(formatSampleInput({
      t: 'tuple',
      v: [{ t: 'tuple', v: [{ t: 'int', v: 42 }] }],
    })).toBe('(42,)')
  })

  it('支持所有标量类型（none / bool / int / float / str / bytes）与特殊字符', () => {
    expect(formatTypedValue({ t: 'none' })).toBe('None')
    expect(formatTypedValue({ t: 'bool', v: true })).toBe('True')
    expect(formatTypedValue({ t: 'bool', v: false })).toBe('False')
    expect(formatTypedValue({ t: 'int', v: 0 })).toBe('0')
    expect(formatTypedValue({ t: 'int', v: -5 })).toBe('-5')
    expect(formatTypedValue({ t: 'int', v: 3 })).toBe('3')
    expect(formatTypedValue({ t: 'float', v: 1.5 })).toBe('1.5')
    expect(formatTypedValue({ t: 'float', v: 2 })).toBe('2.0')
    expect(formatTypedValue({ t: 'float', v: -0 })).toBe('-0.0')

    expect(formatTypedValue({ t: 'str', v: '' })).toBe("''")
    expect(formatTypedValue({ t: 'str', v: 'hello\nworld\t\\' })).toBe("'hello\\nworld\\t\\\\'")
    expect(formatTypedValue({ t: 'str', v: "it's ok" })).toBe('"it\'s ok"')
    expect(formatTypedValue({ t: 'str', v: 'both \' and "' })).toBe('\'both \\\' and "\'')
    expect(formatTypedValue({ t: 'str', v: '中文\x00测试' })).toBe("'中文\\x00测试'")

    // "hi\n" -> base64 "aGkK"
    expect(formatTypedValue({ t: 'bytes', v: 'aGkK' })).toBe("b'hi\\n'")
    expect(formatTypedValue({ t: 'bytes', v: '' })).toBe("b''")
  })

  it('支持空集合、单元素元组、嵌套容器（list / tuple / dict / set / array）', () => {
    expect(formatTypedValue({ t: 'list', v: [] })).toBe('[]')
    expect(formatTypedValue({ t: 'tuple', v: [] })).toBe('()')
    expect(formatTypedValue({ t: 'tuple', v: [{ t: 'int', v: 7 }] })).toBe('(7,)')
    expect(formatTypedValue({ t: 'tuple', v: [{ t: 'int', v: 1 }, { t: 'str', v: 'a' }] })).toBe("(1, 'a')")
    expect(formatTypedValue({ t: 'set', v: [] })).toBe('set()')
    expect(formatTypedValue({ t: 'set', v: [{ t: 'int', v: 1 }, { t: 'int', v: 2 }] })).toBe('{1, 2}')
    expect(formatTypedValue({ t: 'dict', v: [] })).toBe('{}')

    const nestedDict = {
      t: 'dict',
      v: [
        [{ t: 'str', v: 'items' }, { t: 'list', v: [{ t: 'tuple', v: [{ t: 'int', v: 1 }] }, { t: 'none' }] }],
        [{ t: 'int', v: 2 }, { t: 'bool', v: false }],
      ],
    }
    expect(formatTypedValue(nestedDict)).toBe("{'items': [(1,), None], 2: False}")

    // 兼容普通对象形式的 dict.v
    expect(formatTypedValue({ t: 'dict', v: { k: { t: 'int', v: 9 } } })).toBe("{'k': 9}")

    // 密集数值 array 按 shape 重排
    expect(formatTypedValue({
      t: 'array', dtype: 'float64', shape: [2, 2], data: [1, 2.5, 3, 4],
    })).toBe('[[1.0, 2.5], [3.0, 4.0]]')
  })

  it('对普通字符串、非协议对象和非法标签优雅透传或安全回退，绝不抛错', () => {
    expect(formatSampleInput('[1, -2, 3]')).toBe('[1, -2, 3]')
    expect(formatSampleOutput('4')).toBe('4')
    expect(formatSampleOutput('')).toBe('')
    expect(formatSampleOutput(null)).toBe('—')
    expect(formatSampleOutput(undefined)).toBe('—')

    expect(isTypedValue({ t: 'unknown', v: 1 })).toBe(false)
    expect(isTypedValue({ t: 'int', v: 'not-int' })).toBe(false)
    expect(formatTypedValue({ foo: 'bar' })).toBe('{"foo":"bar"}')
    expect(formatTypedValue({ t: 'unknown', v: 1 })).toBe('{"t":"unknown","v":1}')
    expect(formatSampleInput([[1, 2], 3])).toBe('[1, 2], 3')
  })
})
