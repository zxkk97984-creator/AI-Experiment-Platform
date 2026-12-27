// @vitest-environment node
import { spawnSync } from 'node:child_process'
import { mkdtempSync, mkdirSync, readdirSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createRequire } from 'node:module'
import { afterEach, beforeEach, expect, test } from 'vitest'

// Exercise the locked Playwright runner, not a text match against its config.
// No browser, network, credentials, or application data is needed.
const require = createRequire(import.meta.url)
const runner = require.resolve('@playwright/test/cli')
const runtime = JSON.stringify(require.resolve('@playwright/test'))
const config = new URL('../../playwright.config.js', import.meta.url)
let dir
beforeEach(() => {
  dir = mkdtempSync(join(tmpdir(), 'dai-playwright-gate-'))
  mkdirSync(join(dir, 'cases'))
  writeFileSync(join(dir, 'config.mjs'), [
    `import base from ${JSON.stringify(config.href)}`,
    "export default { ...base, testDir: './cases', outputDir: './artifacts', reporter: 'list' }",
  ].join('\n'))
})
afterEach(() => rmSync(dir, { recursive: true, force: true }))

function run(cases, ci = true) {
  writeFileSync(join(dir, 'cases', 'gate.spec.cjs'), `const { test, expect } = require(${runtime});\n${cases}`)
  const env = { ...process.env, FORCE_COLOR: '0' }
  if (ci) env.CI = 'true'
  else delete env.CI
  const result = spawnSync(process.execPath, [runner, 'test', '--config', join(dir, 'config.mjs')], {
    cwd: dir, env, encoding: 'utf8', timeout: 30_000,
  })
  if (result.error) throw result.error
  return { code: result.status, output: result.stdout + result.stderr }
}

test('CI rejects a focused test rather than silently ignoring a failing sibling', () => {
  const cases = "test.only('focused', () => {});\ntest('required', () => expect(1).toBe(2));"
  const ci = run(cases)
  expect(ci.code, ci.output).toBe(1)
  expect(ci.output).toContain('forbidOnly')
  const local = run(cases, false)
  expect(local.code, local.output).toBe(0)
  expect(local.output).toContain('1 passed')
}, 65_000)

test('a CI failure produces a trace on its only attempt; passing tests leave none', () => {
  const result = run("test('clean', () => {});\ntest('broken', () => expect(1).toBe(2));")
  expect(result.code, result.output).toBe(1)
  expect(result.output).toMatch(/1 failed/)
  expect(result.output).toMatch(/1 passed/)
  const traces = readdirSync(join(dir, 'artifacts'), { recursive: true })
    .map(String).filter(p => /(?:^|[/\\])trace\.zip$/.test(p))
  expect(traces).toHaveLength(1)
  expect(traces[0]).toContain('broken')
}, 35_000)
