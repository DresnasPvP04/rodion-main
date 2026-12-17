import { existsSync, readFileSync } from 'node:fs'
import path from 'node:path'

import { expect, test, type Page } from '@playwright/test'

const SAMPLES = path.resolve(import.meta.dirname, '../../samples')
const PASSWORD = 'mot-de-passe-de-test'
const shots = process.env.E2E_SCREENSHOTS
// CI has no official PDF and asks about the fictitious code instead.
const ARTICLE = process.env.E2E_ARTICLE ?? '145'
const EDITION = process.env.E2E_EDITION ?? '2026'
const QUESTION = `Que dit l’article ${ARTICLE} ?`

async function register(page: Page): Promise<string> {
  const email = `e2e-${Date.now()}-${Math.floor(Math.random() * 1e6)}@example.com`
  await page.goto('/')
  await expect(page.getByText('Service disponible')).toBeVisible()
  await page.getByRole('button', { name: /Pas encore de compte/ }).click()
  await page.getByLabel('Adresse e-mail').fill(email)
  await page.getByLabel('Mot de passe').fill(PASSWORD)
  await page.getByLabel('Code d’invitation').fill(process.env.INVITE_CODE ?? 'dev-invite')
  await page.getByRole('button', { name: 'Créer un compte' }).click()
  await expect(page.getByRole('heading', { name: 'Que voulez-vous vérifier ?' })).toBeVisible()
  return email
}

async function ask(page: Page, text: string) {
  await page.getByLabel('Votre message').fill(text)
  await page.getByRole('button', { name: 'Envoyer' }).click()
  await expect(page.getByRole('button', { name: 'Envoyer' })).toBeVisible({ timeout: 30_000 })
}

const shot = async (page: Page, name: string) => {
  if (shots) await page.screenshot({ path: path.join(shots, `${name}.png`) })
}

test.beforeEach(({ page }) => {
  // A blocked resource or an exception is a failure, even if the page looks right.
  page.on('console', (message) => {
    if (/Content.Security.Policy/i.test(message.text())) throw new Error(message.text())
  })
  page.on('pageerror', (error) => {
    throw error
  })
})

test('question, citation, reload, rename, delete, sign out', async ({ page }) => {
  await page.goto('/')
  await shot(page, 'login')
  const email = await register(page)
  await shot(page, 'welcome')

  await ask(page, QUESTION)
  const reply = page.getByRole('region', { name: 'Assistant' }).last()
  await reply
    .getByRole('button', { name: /^Source S1/ })
    .first()
    .click()
  const panel = page.getByRole('complementary', { name: 'Passage cité' })
  await expect(panel.getByRole('heading', { name: `Article ${ARTICLE}` })).toBeVisible()
  await expect(panel).toContainText(`Édition ${EDITION}`)
  await expect(panel).toContainText(/Pages? \d+/)
  await shot(page, 'citation')
  await page.keyboard.press('Escape')
  await expect(panel).toBeHidden()

  await page.reload()
  await expect(page.getByRole('region', { name: 'Vous' })).toHaveText(QUESTION)
  await reply.getByRole('button', { name: 'Réponse utile' }).click()
  await page.getByLabel(/Que faudrait-il corriger/).fill('Clair.')
  await page.locator('form').getByText('Envoyer', { exact: true }).click()
  await expect(page.getByText('Merci pour votre retour.')).toBeVisible()

  const sidebar = page.getByRole('navigation', { name: 'Conversations' })
  await sidebar.getByRole('listitem').hover()
  await sidebar.getByRole('button', { name: /^Renommer/ }).click()
  await page.getByLabel('Nouveau titre').fill('Comptabilité')
  await page.keyboard.press('Enter')
  await expect(sidebar.getByRole('link', { name: 'Comptabilité' })).toBeVisible()
  await sidebar.getByRole('listitem').hover()
  await sidebar.getByRole('button', { name: /^Supprimer/ }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Supprimer' }).click()
  await expect(page).toHaveURL(/\/$/)
  await expect(sidebar.getByText('Vos conversations apparaîtront ici.')).toBeVisible()

  await page.getByRole('button', { name: 'Se déconnecter' }).click()
  await page.getByLabel('Adresse e-mail').fill(email)
  await page.getByLabel('Mot de passe').fill('mauvais mot de passe')
  await page.getByRole('button', { name: 'Se connecter' }).click()
  await expect(page.getByRole('alert')).toContainText('incorrect')
})

test('calculation, invoice with an inconsistency, report', async ({ page }) => {
  test.skip(!existsSync(path.join(SAMPLES, 'facture-total-faux.pdf')), 'run `make samples` first')
  await register(page)
  await ask(page, 'Calcule la TVA sur 1 000 DH HT au taux de 20 %')
  await expect(page.getByRole('region', { name: 'Assistant' }).last()).toContainText('1200.00')

  await page.getByTestId('file-input').setInputFiles(path.join(SAMPLES, 'facture-total-faux.pdf'))
  await expect(page.getByRole('button', { name: /^Retirer facture-total-faux/ })).toBeVisible()
  await ask(page, 'Vérifie cette facture')
  await expect(page.getByText('1 point à vérifier')).toBeVisible()
  await shot(page, 'invoice')

  await ask(page, 'Je confirme. Fais le rapport PDF.')
  const download = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Télécharger' }).click()
  const file = await download
  expect(file.suggestedFilename()).toMatch(/\.pdf$/)
  expect(
    readFileSync(await file.path())
      .subarray(0, 5)
      .toString(),
  ).toBe('%PDF-')
  await shot(page, 'report')

  await page.getByTestId('file-input').setInputFiles({
    name: 'virus.pdf',
    mimeType: 'application/pdf',
    buffer: Buffer.from('MZ not a pdf'),
  })
  await expect(page.getByRole('alert')).toContainText('Format non accepté')
})

test('another user’s conversation does not exist', async ({ page, browser }) => {
  await register(page)
  await ask(page, 'Bonjour')
  const url = page.url()
  const other = await (await browser.newContext()).newPage()
  await register(other)
  await other.goto(url)
  await expect(other.getByText('Cette conversation n’existe pas ou plus.')).toBeVisible()
})

test('stopping an answer keeps what was written', async ({ page }) => {
  await register(page)
  await page.getByLabel('Votre message').fill('Quelles opérations sont soumises à la TVA ?')
  await page.getByRole('button', { name: 'Envoyer' }).click()
  await expect(page.getByRole('region', { name: 'Assistant' })).toContainText('modèle simulé')
  await page.getByRole('button', { name: 'Arrêter la réponse' }).click()
  await expect(page.getByText('Réponse interrompue.')).toBeVisible()
})

test('Arabic and a narrow screen', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 })
  await register(page)
  await ask(page, 'ما هو نص المادة 95؟')
  const question = page.getByRole('region', { name: 'Vous' }).locator('p')
  expect(await question.evaluate((e) => getComputedStyle(e).direction)).toBe('rtl')
  await shot(page, 'mobile')
  const width = await page.evaluate(() => document.documentElement.scrollWidth)
  expect(width).toBeLessThanOrEqual(390)
  await page.getByRole('button', { name: 'Afficher les conversations' }).click()
  await expect(page.getByRole('button', { name: 'Se déconnecter' })).toBeVisible()
})

test('only the conversation scrolls, never the page', async ({ page }) => {
  for (const size of [
    { width: 1280, height: 720 },
    { width: 390, height: 800 },
  ]) {
    await page.setViewportSize(size)
    await register(page)
    // Long whatever the answers are: the loaded texts differ between machines.
    await ask(page, Array.from({ length: 30 }, (_, i) => `Ligne de test ${i + 1}`).join('\n'))
    await ask(page, QUESTION)
    const thread = page.locator('[data-scroller]')
    const gap = () => thread.evaluate((e) => e.scrollHeight - e.scrollTop - e.clientHeight)

    // The conversation is longer than the window, and the view is at its end.
    expect(await thread.evaluate((e) => e.scrollHeight - e.clientHeight)).toBeGreaterThan(200)
    expect(await gap()).toBeLessThanOrEqual(2)
    // The page cannot move: the header and the composer stay where they are.
    const moved = await page.evaluate(() => {
      window.scrollTo(0, 10_000)
      const y = window.scrollY
      window.scrollTo(0, 0)
      return { y, height: document.documentElement.scrollHeight - window.innerHeight }
    })
    expect(moved).toEqual({ y: 0, height: 0 })
    await expect(page.getByRole('banner')).toBeInViewport({ ratio: 1 })
    await expect(page.getByLabel('Votre message')).toBeInViewport({ ratio: 1 })

    // Reading further up brings a way back to the end.
    await thread.evaluate((e) => (e.scrollTop = 0))
    await page.getByRole('button', { name: 'Aller à la fin de la conversation' }).click()
    await expect.poll(gap).toBeLessThanOrEqual(2)
    await page.evaluate(() => localStorage.clear())
  }
})

test('the conversation list closes with Escape on a narrow screen', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 })
  await register(page)
  const open = page.getByRole('button', { name: 'Afficher les conversations' })
  const close = page.getByRole('button', { name: 'Fermer les conversations' })
  await open.click()
  await expect(close).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(close).toBeHidden()
  await expect(open).toBeFocused()
})

test('the composer starts in the middle, above the suggestions, then goes under the conversation', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 720 })
  await register(page)
  const composer = page.getByLabel('Votre message')
  const suggestion = page.getByRole('button', { name: /^Que dit l’article/ })
  const top = async (locator: typeof composer) => (await locator.boundingBox())!.y
  expect(await top(composer)).toBeLessThan(450)
  expect(await top(suggestion)).toBeGreaterThan(await top(composer))

  await suggestion.click()
  await expect(composer).toHaveValue(/^Que dit l’article/)
  await page.getByRole('button', { name: 'Envoyer' }).click()
  await expect(page.getByRole('button', { name: 'Envoyer' })).toBeVisible({ timeout: 30_000 })
  // Sent: the composer is empty (the suggestion does not come back) and at the bottom.
  await expect(composer).toHaveValue('')
  await expect(suggestion).toBeHidden()
  expect(await top(composer)).toBeGreaterThan(600)
})

test('the list of conversations can be put away, brought back and resized', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 720 })
  await register(page)
  const list = page.getByRole('navigation', { name: 'Conversations' })
  const width = () => list.evaluate((e) => Math.round(e.getBoundingClientRect().width))
  expect(await width()).toBe(288)

  const edge = page.getByRole('separator', { name: /Largeur/ })
  const drag = async (to: number) => {
    const box = (await edge.boundingBox())!
    await page.mouse.move(box.x + box.width / 2, 300)
    await page.mouse.down()
    await page.mouse.move(to, 300, { steps: 5 })
    await page.mouse.up()
  }
  await drag(400)
  expect(await width()).toBe(400)
  await drag(20)
  expect(await width()).toBe(220) // the minimum

  const close = page.getByRole('button', { name: 'Fermer les conversations' })
  const open = page.getByRole('button', { name: 'Afficher les conversations' })
  await close.click()
  await expect(list).toBeHidden()
  await expect(open).toBeFocused()
  // Both choices are kept for the next visit.
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Que voulez-vous vérifier ?' })).toBeVisible()
  await expect(list).toBeHidden()
  await open.click()
  await expect(close).toBeFocused()
  expect(await width()).toBe(220)
})
