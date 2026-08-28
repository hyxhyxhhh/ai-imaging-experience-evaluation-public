import { expect, test, type Page } from '@playwright/test'
import { mkdir, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const testDirectory = path.dirname(fileURLToPath(import.meta.url))
const root = path.resolve(testDirectory, '../../..')
const artifactDirectory = path.join(root, 'tests', 'artifacts', 'web-mvp')
const restartFlag = path.join(artifactDirectory, 'restart-api.flag')
test.describe.configure({ mode: 'serial' })

let conversationUrl = ''

test.beforeAll(async () => {
  await mkdir(artifactDirectory, { recursive: true })
})

test('empty state, 202 command, persisted assistant answer, and refresh recovery', async ({ page }) => {
  const errors = trackBrowserErrors(page)
  await page.goto('/chat')
  await expect(page.getByRole('heading', { name: '今天要评测什么？' })).toBeVisible()
  await expect(page.getByText('部门已批准').first()).toBeVisible()
  await expect(page.getByText('评分事实已就绪')).toBeVisible()
  await expect(page.locator('body')).not.toContainText(/FakeProvider|demo_fixture|unverified|非正式结论|演示环境/)
  await assertNoHorizontalOverflow(page)
  await page.screenshot({ path: path.join(artifactDirectory, 'empty-1440x900.png'), fullPage: true })

  await page.getByRole('button', { name: '新建会话' }).click()
  await expect(page).toHaveURL(/\/chat\/[0-9a-f-]+$/)
  conversationUrl = page.url()
  const composer = page.getByLabel('输入评测问题')
  await composer.fill('请计算 CN5C 的基础档位并说明依据')

  let releaseSubmit: (() => void) | undefined
  const submitGate = new Promise<void>((resolve) => { releaseSubmit = resolve })
  await page.route('**/api/v1/conversations/*/messages', async (route) => {
    const response = await route.fetch()
    await submitGate
    await route.fulfill({ response })
  }, { times: 1 })

  const submitPromise = page.waitForResponse((response) =>
    response.url().includes('/messages') && response.request().method() === 'POST',
  )
  await page.getByRole('button', { name: '发送消息' }).click()
  await expect(page.getByText('正在提交', { exact: true })).toBeVisible()
  const publicStages = page.getByRole('list', { name: '可审计处理阶段' })
  await expect(publicStages.getByRole('listitem')).toHaveCount(4)
  await expect(publicStages.getByText('理解问题')).toBeVisible()
  await expect(publicStages.getByText('检索审批资料 / 查询评分事实')).toBeVisible()
  await expect(publicStages.getByText('校验权威结果')).toBeVisible()
  await expect(publicStages.getByText('组织回答')).toBeVisible()
  await page.screenshot({ path: path.join(artifactDirectory, 'processing-1440x900.png'), fullPage: true })
  releaseSubmit?.()
  const submitResponse = await submitPromise
  expect(submitResponse.status()).toBe(202)
  const resultCard = page.getByRole('region', { name: 'CN5C · 基础档位' })
  await expect(resultCard).toBeVisible()
  await expect(resultCard.getByText('已审批来源 · 确定性计算')).toBeVisible()
  await expect(resultCard.getByText('100', { exact: true })).toHaveCount(2)
  await expect(resultCard.getByText('基础档位，不含未具备变量的扣分项')).toBeVisible()
  await expect(page.getByRole('heading', { name: '结论' })).toBeVisible()
  await expect(page.getByRole('heading', { name: '事实依据' })).toBeVisible()
  await expect(page.getByRole('heading', { name: '业务解读' })).toBeVisible()
  await expect(page.getByRole('heading', { name: '建议' })).toBeVisible()
  await expect(page.getByRole('heading', { name: '适用边界' })).toBeVisible()
  await page.screenshot({
    path: path.join(artifactDirectory, 'answer-hierarchy-1440x900.png'),
    fullPage: true,
  })
  const analysisSummary = page.getByText('分析摘要与处理依据')
  await expect(analysisSummary).toBeVisible()
  await analysisSummary.click()
  await expect(page.getByText('PostgreSQL 权威评分事实')).toBeVisible()
  await expect(page.getByText('2 条精确测量依据')).toBeVisible()
  await analysisSummary.scrollIntoViewIfNeeded()
  await page.screenshot({
    path: path.join(artifactDirectory, 'analysis-summary-1440x900.png'),
    fullPage: true,
  })
  await resultCard.getByText('查看规则与来源').click()
  await expect(resultCard.getByText('AG23', { exact: true })).toBeVisible()
  const completedAssistant = page.getByTestId('active-assistant-message')
  await expect(completedAssistant).toHaveClass(/answer-ready/)
  await expect(completedAssistant.getByText('处理完成')).toHaveText('处理完成')
  await expect(completedAssistant.locator(".command-stage-list [data-stage-state='complete']")).toHaveCount(4)
  await page.screenshot({ path: path.join(artifactDirectory, 'completed-1440x900.png'), fullPage: true })
  await expect(page).toHaveScreenshot('formal-completed.png', {
    animations: 'disabled',
    mask: dynamicMasks(page),
  })

  await page.reload()
  await expect(page.getByRole('region', { name: 'CN5C · 基础档位' })).toBeVisible()
  expect(errors).toEqual([])
})

test('approved comparison is responsive and marks out-of-range facts unavailable', async ({ page }) => {
  const errors = trackBrowserErrors(page)
  await page.goto('/chat')
  await page.getByRole('button', { name: '新建会话' }).click()
  await expect(page).toHaveURL(/\/chat\/[0-9a-f-]+$/)
  await page.getByLabel('输入评测问题').fill('对比全部机型的最大丢帧数基础档位')
  await page.getByRole('button', { name: '发送消息' }).click()
  const resultCard = page.getByRole('region', {
    name: 'VIVO V60、CN7C、CN5C、Reno15 5G · 基础档位对比',
  })
  await expect(resultCard).toBeVisible()
  await expect(resultCard.locator('.score-item')).toHaveCount(8)
  await expect(resultCard.getByText('暂不可评分')).toHaveCount(2)
  await assertNoHorizontalOverflow(page)
  await page.screenshot({
    path: path.join(artifactDirectory, 'comparison-1440x900.png'),
    fullPage: true,
  })

  await page.setViewportSize({ width: 390, height: 844 })
  await assertNoHorizontalOverflow(page)
  await page.screenshot({
    path: path.join(artifactDirectory, 'comparison-mobile-390x844.png'),
    fullPage: true,
  })
  expect(errors).toEqual([])
})

test('rename, archive confirmation, and archived send boundary survive refresh', async ({ page }) => {
  const errors = trackBrowserErrors(page)
  await page.goto(conversationUrl)
  const activeConversation = page.locator('.conversation-list-item.is-active')
  await activeConversation.getByRole('button', { name: '新对话 的更多操作' }).click()
  await page.getByRole('menuitem', { name: '重命名' }).click()
  await page.getByLabel('会话标题').fill('领导评测工作会话')
  await page.getByRole('button', { name: /保\s*存/ }).click()
  await expect(page.getByRole('heading', { name: '领导评测工作会话' })).toBeVisible()

  await activeConversation.getByRole('button', { name: '领导评测工作会话 的更多操作' }).click()
  await page.getByRole('menuitem', { name: '归档' }).click()
  const dialog = page.getByRole('dialog', { name: '归档会话' })
  await expect(dialog).toContainText('关联的业务事实不会被删除')
  await dialog.getByRole('button', { name: /确\s*认\s*归\s*档/ }).click()
  await expect(page.getByLabel('输入评测问题')).toBeDisabled()
  await page.reload()
  await expect(activeConversation.getByText('已归档')).toBeVisible()
  await expect(page.getByLabel('输入评测问题')).toBeDisabled()
  expect(errors).toEqual([])
})

test('API stop, explicit unavailable state, restart, and PostgreSQL recovery', async ({ page }) => {
  const errors = trackBrowserErrors(page)
  await page.goto(conversationUrl)
  await writeFile(restartFlag, 'restart', { encoding: 'utf8' })
  await expect(page.getByText('API 不可用')).toBeVisible({ timeout: 15_000 })
  await page.screenshot({ path: path.join(artifactDirectory, 'api-unavailable-1440x900.png'), fullPage: true })
  await expect(page.getByText('API 已连接')).toBeVisible({ timeout: 30_000 })
  await page.reload()
  await expect(page.getByRole('heading', { name: '领导评测工作会话' })).toBeVisible()
  await expect(page.getByRole('region', { name: 'CN5C · 基础档位' })).toBeVisible()
  const expectedOutageErrors = errors.filter((item) => item.includes('502 (Bad Gateway)'))
  expect(expectedOutageErrors.length).toBeGreaterThan(0)
  expect(errors.filter((item) => !item.includes('502 (Bad Gateway)'))).toEqual([])
})

for (const viewport of [
  { name: 'desktop-1366', width: 1366, height: 768 },
  { name: 'tablet-1024', width: 1024, height: 768 },
  { name: 'mobile-390', width: 390, height: 844 },
]) {
  test(`${viewport.name} layout has no overflow and preserves the composer`, async ({ page }) => {
    const errors = trackBrowserErrors(page)
    await page.setViewportSize({ width: viewport.width, height: viewport.height })
    await page.goto('/chat')
    await expect(page.getByLabel('输入评测问题')).toBeVisible()
    if (viewport.width < 1024) {
      await page.getByRole('button', { name: '打开会话侧栏' }).click()
      const drawerSidebar = page.getByRole('complementary', { name: '会话侧栏' }).last()
      await expect(drawerSidebar).toBeVisible()
      await expect.poll(async () => (await drawerSidebar.boundingBox())?.x ?? -1).toBeGreaterThanOrEqual(0)
      const drawerBox = await drawerSidebar.boundingBox()
      expect(drawerBox?.width).toBeGreaterThan(250)
      await assertProductMarkCentered(drawerSidebar.locator('.product-mark'))
    } else {
      const sidebar = page.getByRole('complementary', { name: '会话侧栏' })
      await expect(sidebar).toBeVisible()
      await assertProductMarkCentered(sidebar.locator('.product-mark'))
      await page.getByRole('button', { name: '收起会话侧栏' }).click()
      await assertProductMarkCentered(sidebar.locator('.product-mark'))
      await page.getByRole('button', { name: '展开会话侧栏' }).click()
    }
    await assertNoHorizontalOverflow(page)
    await page.screenshot({
      path: path.join(artifactDirectory, `${viewport.name}.png`),
      fullPage: true,
    })
    if (viewport.name === 'mobile-390') {
      await expect(page).toHaveScreenshot('formal-mobile-drawer.png', {
        animations: 'disabled',
        mask: dynamicMasks(page),
      })
    }
    expect(errors).toEqual([])
  })
}

test('proxy strips browser authorization and does not expose the token to browser storage or bundle state', async ({ page }) => {
  await page.setExtraHTTPHeaders({ Authorization: 'Bearer browser-controlled-value' })
  await page.goto('/chat')
  await expect(page.getByText('API 已连接')).toBeVisible()
  const browserSecrets = await page.evaluate(() => ({
    localStorage: JSON.stringify(localStorage),
    sessionStorage: JSON.stringify(sessionStorage),
    html: document.documentElement.outerHTML,
  }))
  expect(browserSecrets.localStorage).not.toContain('Bearer')
  expect(browserSecrets.sessionStorage).not.toContain('Bearer')
  expect(browserSecrets.html).not.toContain('LOCAL_MVP_AUTH_TOKEN')
})

function dynamicMasks(page: Page) {
  return [
    page.locator('.conversation-list'),
    page.locator('.sidebar-section-heading .ant-tag'),
    page.locator('time'),
  ]
}

async function assertNoHorizontalOverflow(page: Page) {
  const dimensions = await page.evaluate(() => ({
    body: document.body.scrollWidth,
    root: document.documentElement.scrollWidth,
    viewport: window.innerWidth,
  }))
  expect(dimensions.body).toBeLessThanOrEqual(dimensions.viewport)
  expect(dimensions.root).toBeLessThanOrEqual(dimensions.viewport)
}

async function assertProductMarkCentered(mark: ReturnType<Page['locator']>) {
  const metrics = await mark.evaluate((element) => {
    const style = getComputedStyle(element)
    const box = element.getBoundingClientRect()
    const range = document.createRange()
    range.selectNodeContents(element)
    const glyph = range.getBoundingClientRect()
    return {
      display: style.display,
      placeItems: style.placeItems,
      xOffset: Math.abs((box.left + box.width / 2) - (glyph.left + glyph.width / 2)),
      yOffset: Math.abs((box.top + box.height / 2) - (glyph.top + glyph.height / 2)),
    }
  })
  expect(metrics.display).toBe('grid')
  expect(metrics.placeItems).toBe('center')
  expect(metrics.xOffset).toBeLessThanOrEqual(1)
  expect(metrics.yOffset).toBeLessThanOrEqual(1)
}

function trackBrowserErrors(page: Page) {
  const errors: string[] = []
  page.on('console', (message) => {
    if (message.type() === 'warning' || message.type() === 'error') errors.push(message.text())
  })
  page.on('pageerror', (error) => errors.push(error.message))
  return errors
}
