import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, nextTick, ref } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { labsAPI } from '../../../api/labs.js'
import { useWizard } from '../useWizard.js'

vi.mock('../../../api/labs.js', () => ({ labsAPI: { saveWizard: vi.fn(), wizard: vi.fn() } }))

let wrapper
function setup() {
  const config = ref({ requirements: '已确认' })
  const emit = vi.fn()
  let wizard
  wrapper = mount(defineComponent({
    setup() {
      wizard = useWizard({ wizard: true, kind: 'module', entryId: 7 }, config, emit)
      wizard.restore({ revision: 3, current: 2, state: {} }, null)
      return () => null
    },
  }))
  return { config, emit, wizard }
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  vi.resetAllMocks()
})
afterEach(() => {
  if (wrapper?.exists()) wrapper.unmount()
  vi.useRealTimers()
})

describe('实验向导在途自动保存', () => {
  it.each(['先响应', '先到防抖时间', '先离开页面'])('慢保存期间恢复原值（%s），用新修订号保存最终输入', async order => {
    const { config, emit, wizard } = setup()
    let acknowledge
    labsAPI.saveWizard
      .mockImplementationOnce(() => new Promise(resolve => { acknowledge = resolve }))
      .mockResolvedValueOnce({ data: { revision: 5 } })

    config.value.requirements = '临时修改'
    await nextTick()
    await vi.advanceTimersByTimeAsync(700)
    expect(labsAPI.saveWizard).toHaveBeenCalledTimes(1)
    config.value.requirements = '已确认'
    await nextTick()
    if (order === '先到防抖时间') await vi.advanceTimersByTimeAsync(700)
    if (order === '先离开页面') wrapper.unmount()
    acknowledge({ data: { revision: 4 } })
    await flushPromises()
    await vi.advanceTimersByTimeAsync(700)
    expect(labsAPI.saveWizard).toHaveBeenCalledTimes(2)
    expect(labsAPI.saveWizard.mock.calls.map(([, , body]) =>
      [body.revision, body.state.config.requirements])).toEqual([[3, '临时修改'], [4, '已确认']])
    expect(wizard.status.value).toBe('已自动保存')
    expect(emit).toHaveBeenLastCalledWith('pending', false)
  })

  it('原请求发生版本冲突时保留本地撤回，不得自动覆盖其他窗口', async () => {
    const { config, wizard } = setup()
    const remote = { revision: 4, current: 2, state: { config: { requirements: '另一窗口' } } }
    let rejectSave
    labsAPI.saveWizard.mockImplementationOnce(() => new Promise((_, reject) => { rejectSave = reject }))
    labsAPI.wizard.mockResolvedValueOnce({ data: remote })
    config.value.requirements = '临时修改'
    await nextTick()
    await vi.advanceTimersByTimeAsync(700)
    config.value.requirements = '已确认'
    await nextTick()
    rejectSave({ response: { status: 409 } })
    await flushPromises()
    await vi.advanceTimersByTimeAsync(700)
    expect(labsAPI.saveWizard).toHaveBeenCalledTimes(1)
    expect(wizard.conflict.value).toEqual(remote)
    expect(config.value.requirements).toBe('已确认')
  })
})
