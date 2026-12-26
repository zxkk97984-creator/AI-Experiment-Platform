import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: './e2e',
  timeout: 60000,
  // 所有用例共享同一份种子数据（同一学生、同一考试/作业），
  // 并行执行会互相污染提交、进度与学习记录，因此强制串行。
  fullyParallel: false,
  workers: 1,
  // 单个本地调试用的 test.only 不应让 CI 忽略其余的浏览器流程。
  forbidOnly: Boolean(process.env.CI),
  // 流程会写入考试/提交状态；复用同一数据库自动重试会产生假失败。
  retries: 0,
  use: {
    baseURL: process.env.E2E_BASE_URL || 'http://localhost:8080',
    trace: process.env.CI ? 'retain-on-failure' : 'off',
    screenshot: 'only-on-failure',
  },
  webServer: process.env.CI ? [] : [],  // 外部提供 API/前端
})
