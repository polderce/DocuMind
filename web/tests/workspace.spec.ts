import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'
import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { join } from 'node:path'

const credentials = () => ({
  email: `reader-${randomUUID().slice(0, 8)}@example.com`,
  password: randomUUID(),
})
const excerpt = 'The firmware deploy window starts at 09:00 UTC on Tuesdays.'
const content = excerpt + '\nUse the staging checklist before the rollout.'

async function register(page: Page, account: ReturnType<typeof credentials>) {
  await page.getByRole('link', { name: 'Create an account' }).click()
  await expect(page.getByRole('heading', { name: 'Create your account' })).toBeVisible()
  await page.getByLabel('Email address').fill(account.email)
  await page.getByLabel('Password').fill(account.password)
  await expect(page.getByLabel('Email address')).toHaveValue(account.email)
  await expect(page.getByLabel('Password')).toHaveValue(account.password)
  const registration = page.waitForResponse((response) =>
    new URL(response.url()).pathname === '/api/auth/register',
  )
  await page.getByRole('button', { name: 'Create account' }).click()
  expect((await registration).status()).toBe(201)
  await expect(page.getByText('Account created. Sign in to get started.')).toBeVisible()
}

async function signIn(page: Page, account: ReturnType<typeof credentials>) {
  await page.getByLabel('Email address').fill(account.email)
  await page.getByLabel('Password').fill(account.password)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Sign out' })).toBeVisible()
}

async function createBase(page: Page, name: string) {
  await page.getByRole('main').getByRole('button', { name: /New knowledge base/ }).click()
  await page.getByRole('dialog').getByLabel('Name').fill(name)
  await page.getByRole('dialog').getByRole('button', { name: 'Create knowledge base' }).click()
  await expect(page.getByRole('main').getByRole('heading', { name })).toBeVisible()
}

async function upload(page: Page, name: string, file: string | Buffer) {
  await page.getByRole('button', { name: /Upload document/ }).click()
  const modal = page.getByRole('dialog')
  await modal.getByLabel('File').setInputFiles({
    name,
    mimeType: name.endsWith('.pdf') ? 'application/pdf' : 'text/plain',
    buffer: typeof file === 'string' ? Buffer.from(file) : file,
  })
  await modal.getByRole('button', { name: 'Upload', exact: true }).click()
  return page.getByRole('row').filter({ hasText: name })
}

async function screenshot(page: Page, filename: string) {
  const directory = process.env.WEB_SCREENSHOTS
  if (directory) {
    await page.evaluate(() => window.scrollTo(0, 0))
    await page.screenshot({ path: join(directory, filename), animations: 'disabled' })
  }
}

test('document and chat workflows use the isolated FastAPI backend', async ({ page }) => {
  const owner = credentials()
  const other = credentials()
  await page.goto('/')
  await register(page, owner)
  await signIn(page, owner)
  const workspace = page.getByRole('main')
  await expect(workspace.getByRole('heading', { name: 'Knowledge bases', exact: true })).toBeVisible()
  await page.clock.setFixedTime(new Date(Date.now() + 11 * 60_000))
  const rotation = page.waitForResponse((response) =>
    new URL(response.url()).pathname === '/api/auth/refresh' && response.status() === 200,
  )
  await createBase(page, 'Platform operations')
  await rotation
  await workspace.getByRole('button', { name: 'Rename', exact: true }).click()
  await page.getByRole('dialog').getByLabel('Name').fill('Platform runbooks')
  await page.getByRole('dialog').getByRole('button', { name: 'Save name' }).click()
  await expect(workspace.getByRole('heading', { name: 'Platform runbooks' })).toBeVisible()

  const source = await upload(page, 'release-runbook.txt', content)
  await expect(source.getByText('Ready', { exact: true })).toBeVisible({ timeout: 20_000 })
  const failed = await upload(page, 'handover-notes.txt', 'The on-call handover starts at 08:00 UTC.')
  await expect(failed.getByText('Failed', { exact: true })).toBeVisible({ timeout: 25_000 })
  await expect(failed.getByText('Document processing failed')).toBeVisible()
  const retryResponse = page.waitForResponse((response) =>
    new URL(response.url()).pathname.endsWith('/reprocess'),
  )
  await failed.getByRole('button', { name: /Retry processing/ }).click()
  const retry = await retryResponse
  expect(retry.status()).toBe(202)
  expect(await retry.json()).toMatchObject({ status: 'pending' })
  await expect(workspace.getByText('Reprocessing requested.')).toBeVisible()
  await expect(failed.getByText('Ready', { exact: true })).toBeVisible({ timeout: 20_000 })
  const printPage = await page.context().newPage()
  await printPage.setContent('<h1>Deployment checklist</h1><p>Confirm the staging build before each rollout.</p>')
  const pdf = await printPage.pdf({ format: 'A4' })
  await printPage.close()
  const checklist = await upload(page, 'deployment-checklist.pdf', pdf)
  await expect(checklist.getByText('Ready', { exact: true })).toBeVisible({ timeout: 20_000 })
  await screenshot(page, 'documents.png')
  await checklist.getByRole('button', { name: 'Delete deployment-checklist.pdf' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Delete', exact: true }).click()
  await expect(checklist).toHaveCount(0)
  const downloadPromise = page.waitForEvent('download')
  await source.getByRole('button', { name: /Download/ }).click()
  const download = await downloadPromise
  expect(download.suggestedFilename()).toBe('release-runbook.txt')
  expect(await readFile(await download.path(), 'utf8')).toBe(content)
  await failed.getByRole('button', { name: 'Delete handover-notes.txt' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Delete', exact: true }).click()
  await expect(failed).toHaveCount(0)

  await workspace.getByRole('link', { name: /Start a conversation/ }).click()
  await expect(workspace.getByRole('radio', { name: 'Knowledge base', exact: true })).toBeChecked()
  await workspace.getByRole('button', { name: 'Start conversation', exact: true }).click()
  const question = workspace.getByLabel('Your question')
  await question.fill('When is the firmware deploy window?')
  await workspace.getByRole('button', { name: /Send question/ }).click()
  await expect(workspace.getByText(excerpt, { exact: true })).toBeVisible()
  const chatURL = page.url()
  const citation = workspace.getByRole('button', { name: /release-runbook.txt/ })
  await citation.click()
  const modal = page.getByRole('dialog')
  await expect(modal.getByRole('heading', { name: 'Current source passage' })).toBeVisible()
  await expect(modal.getByText(content, { exact: false }).first()).toBeVisible()
  await screenshot(page, 'source-reference.png')
  await modal.getByRole('button', { name: 'Close dialog' }).click()
  await screenshot(page, 'conversation.png')
  await page.setViewportSize({ width: 390, height: 930 })
  await expect(page.getByRole('button', { name: 'Menu' })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await screenshot(page, 'conversation-mobile.png')
  await page.setViewportSize({ width: 1280, height: 900 })

  await question.fill('Simulate a provider outage')
  await workspace.getByRole('button', { name: /Send question/ }).click()
  await expect(workspace.getByRole('alert')).toContainText('answer service is temporarily unavailable')
  await expect(question).toHaveValue('Simulate a provider outage')
  await question.fill('Is it safe to deploy on Sunday?')
  await workspace.getByRole('button', { name: /Send question/ }).click()
  await expect(workspace.getByText(/There was not enough evidence/)).toBeVisible()
  await expect(workspace.getByRole('button', { name: /release-runbook.txt/ })).toHaveCount(1)

  await workspace.getByRole('link', { name: /New conversation/ }).click()
  await workspace.getByRole('radio', { name: 'Single document' }).check()
  await workspace.getByRole('combobox', { name: 'Document' }).selectOption({ label: 'release-runbook.txt · Platform runbooks' })
  await workspace.getByRole('button', { name: 'Start conversation', exact: true }).click()
  await expect(workspace.getByRole('heading', { name: 'release-runbook.txt', exact: true })).toBeVisible()
  await workspace.getByRole('link', { name: /New conversation/ }).click()
  await expect(workspace.getByRole('radio', { name: 'My collection' })).toBeChecked()
  await workspace.getByRole('button', { name: 'Start conversation', exact: true }).click()
  await expect(workspace.getByRole('heading', { name: 'My collection', exact: true })).toBeVisible()

  await page.getByRole('navigation', { name: 'Workspace' }).getByRole('link', { name: 'Platform runbooks', exact: true }).click()
  await workspace.getByRole('button', { name: 'Delete knowledge base' }).click()
  await expect(modal.getByText(/all its documents, files, and searchable content/)).toBeVisible()
  await modal.getByRole('button', { name: 'Delete base and documents' }).click()
  await expect(workspace.getByText('Knowledge base deleted.')).toBeVisible()
  await createBase(page, 'Temporary operations')
  await workspace.getByRole('button', { name: 'Delete knowledge base' }).click()
  await modal.getByRole('button', { name: 'Delete', exact: true }).click()
  await expect(workspace.getByText('Knowledge base deleted.')).toBeVisible()
  await createBase(page, 'Private drafts')
  const privateBaseURL = page.url()
  await page.getByRole('navigation', { name: 'Workspace' }).getByRole('link', { name: 'Conversations', exact: true }).click()
  await workspace.locator('a').filter({ hasText: 'Knowledge base conversation' }).click()
  await expect(workspace.getByText(/source for this conversation was deleted/)).toBeVisible()
  await expect(workspace.getByRole('button', { name: /Send question/ })).toBeDisabled()
  await expect(citation).toContainText('Unavailable source')
  await citation.click()
  await expect(modal.getByText(/Unavailable source/)).toBeVisible()
  await expect(modal.getByRole('heading', { name: 'Saved quote' })).toBeVisible()
  await expect(modal.getByText(content, { exact: false }).first()).toBeVisible()
  await modal.getByRole('button', { name: 'Close dialog' }).click()
  await screenshot(page, 'unavailable-source.png')

  expect(await page.evaluate(() => [localStorage.length, sessionStorage.length])).toEqual([0, 0])
  const revoke = page.waitForResponse((response) =>
    new URL(response.url()).pathname === '/api/auth/logout' && response.status() === 204,
  )
  await page.getByRole('button', { name: 'Sign out' }).click()
  await revoke
  await expect(page.getByRole('heading', { name: 'Welcome back' })).toBeVisible()
  await register(page, other)
  // Hold the second account's list responses so a stale cache would be visible.
  let releaseLists: () => void = () => {}
  const listsReady = new Promise<void>((resolve) => { releaseLists = resolve })
  const listRequests = (url: URL) => ['/api/knowledge-bases', '/api/conversations'].includes(url.pathname)
  await page.route(listRequests, async (route) => {
    await listsReady
    await route.continue()
  })
  try {
    await signIn(page, other)
    await expect(workspace.getByText('Loading knowledge bases…')).toBeVisible()
    await expect(page.getByText('Private drafts', { exact: true })).toHaveCount(0)
    await page.getByRole('navigation', { name: 'Workspace' }).getByRole('link', { name: 'Conversations', exact: true }).click()
    await expect(workspace.getByText('Loading conversations…')).toBeVisible()
    await expect(workspace.getByText('Knowledge base conversation')).toHaveCount(0)
  } finally {
    releaseLists()
    await page.unrouteAll({ behavior: 'wait' })
  }
  await expect(workspace.getByText('No conversations yet')).toBeVisible()
  await page.getByRole('navigation', { name: 'Workspace' }).getByRole('link', { name: 'Knowledge bases', exact: true }).click()
  await expect(workspace.getByText('No knowledge bases yet')).toBeVisible()
  await page.goto(privateBaseURL)
  await signIn(page, other)
  await expect(workspace.getByText('Knowledge base unavailable')).toBeVisible()
  await page.goto(chatURL)
  await signIn(page, other)
  await expect(workspace.getByText('Could not open this conversation.')).toBeVisible()
  await expect(workspace.getByText(excerpt, { exact: true })).toHaveCount(0)
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Welcome back' })).toBeVisible()
})

test('Compose release answers a synthetic question through native Bionic', async ({ page }) => {
  test.setTimeout(180_000)
  const account = credentials()
  const passage = 'The dispatch code for the Orion exercise is GLASS-82.'
  await page.goto('/')
  await register(page, account)
  await signIn(page, account)
  await createBase(page, 'Orion exercise')
  const document = await upload(page, 'exercise-dispatch.txt', passage)
  await expect(document.getByText('Ready', { exact: true })).toBeVisible({ timeout: 55_000 })

  const workspace = page.getByRole('main')
  await workspace.getByRole('link', { name: /Start a conversation/ }).click()
  await workspace.getByRole('button', { name: 'Start conversation', exact: true }).click()
  await workspace.getByLabel('Your question').fill('What is the dispatch code for the Orion exercise?')
  await workspace.getByRole('button', { name: /Send question/ }).click()
  const citation = workspace.getByRole('button', { name: /exercise-dispatch.txt/ })
  await expect(citation).toBeVisible({ timeout: 100_000 })
  await expect(workspace.getByText(/GLASS-82/)).toBeVisible()

  await page.reload()
  await expect(page.getByRole('heading', { name: 'Welcome back' })).toBeVisible()
  await signIn(page, account)
  await expect(workspace.getByText(/GLASS-82/)).toBeVisible()
  await citation.click()
  const modal = page.getByRole('dialog')
  await expect(modal.getByRole('heading', { name: 'Current source passage' })).toBeVisible()
  await expect(modal.getByText(passage, { exact: true }).first()).toBeVisible()
  await screenshot(page, 'native-source.png')
  await modal.getByRole('button', { name: 'Close dialog' }).click()
  await page.getByRole('button', { name: 'Sign out' }).click()
  await expect(page.getByRole('heading', { name: 'Welcome back' })).toBeVisible()
})
