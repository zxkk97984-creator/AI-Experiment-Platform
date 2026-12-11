import { afterEach, expect, it, vi } from 'vitest'
import { randomUuid } from '../randomUuid.js'

afterEach(() => vi.unstubAllGlobals())

it('creates a UUID v4 when HTTP exposes getRandomValues without randomUUID', () => {
  vi.stubGlobal('crypto', { getRandomValues: bytes => bytes.fill(0xff) })
  expect(randomUuid()).toBe('ffffffff-ffff-4fff-bfff-ffffffffffff')
})
