// The small panel: a 2.8-inch ILI9341, 320x240 at scale 1 (the desk's way round), and 240x320
// for the other way. Pictures of every state, compared with approved images like the other suites,
// plus the header following a turn.
import { expect, test } from '@playwright/test'
import { openApp, openChat, say, settle } from './helpers'

test.use({ viewport: { width: 320, height: 240 }, deviceScaleFactor: 1 })

for (const theme of ['dark', 'light'] as const) {
  test.describe(`mini ${theme}`, () => {
    test('chat, with the time in the header', async ({ page }) => {
      await openChat(page, { theme })
      await expect(page.locator('.minibar .mb-time')).toHaveText('10:30')
      await expect(page.locator('.topbar, .presence')).toHaveCount(0)
      await settle(page)
      await expect(page).toHaveScreenshot(`m-chat-${theme}.png`)
    })

    test('a fresh chat after a quiet spell, with the way back', async ({ page }) => {
      await openApp(page, { theme, mock: 'fresh' })
      await expect(page.getByRole('button', { name: /Back to the earlier chat/ })).toBeVisible()
      await expect(page.locator('.mb-line2')).toHaveText('New chat')
      await settle(page)
      await expect(page).toHaveScreenshot(`m-fresh-${theme}.png`)
    })

    test('earlier chats', async ({ page }) => {
      await openChat(page, { theme })
      await page.keyboard.press('Control+o')
      await expect(page.getByRole('dialog', { name: 'Earlier chats' })).toBeVisible()
      await expect(page.getByText('Can you find a recipe')).toBeVisible()
      await page.waitForTimeout(400)
      await expect(page).toHaveScreenshot(`m-earlier-${theme}.png`)
    })

    test('working: the header says what Hermes is doing', async ({ page }) => {
      await openChat(page, { theme })
      await page.locator('textarea').fill('wait for it')
      await page.keyboard.press('Enter')
      await expect(page.locator('.mb-line2')).toHaveText('Reading notes/garden.md')
      await expect(page.getByText('Let me check the forecast and your garden notes first.')).toBeVisible()
      // The tools are named once, in the header, not again in the reply.
      await expect(page.locator('.msg-agent.live .tools')).toBeHidden()
      await settle(page)
      await expect(page).toHaveScreenshot(`m-working-${theme}.png`)
    })

    test('approval: the card replaces the message box, Stop moves to the header', async ({ page }) => {
      await openChat(page, { theme })
      await page.locator('textarea').fill('approve this')
      await page.keyboard.press('Enter')
      await expect(page.getByRole('button', { name: 'Allow once' })).toBeInViewport()
      await expect(page.getByRole('button', { name: 'Deny' })).toBeInViewport()
      await expect(page.locator('.composer')).toBeHidden()
      await expect(page.locator('.mb-stop')).toBeVisible()
      await settle(page)
      await expect(page).toHaveScreenshot(`m-approval-${theme}.png`)
    })

    test('question', async ({ page }) => {
      await openChat(page, { theme })
      await page.locator('textarea').fill('ask me')
      await page.keyboard.press('Enter')
      await expect(page.getByRole('button', { name: 'Family' })).toBeInViewport()
      await expect(page.getByRole('button', { name: 'Send' })).toBeInViewport()
      await settle(page)
      await expect(page).toHaveScreenshot(`m-question-${theme}.png`)
    })

    test('long reply', async ({ page }) => {
      await openChat(page, { theme })
      await say(page, 'something long', { full: true })
      await page.locator('.md table').scrollIntoViewIfNeeded()
      await settle(page)
      await expect(page).toHaveScreenshot(`m-long-${theme}.png`)
    })

    test('media reply', async ({ page }) => {
      await openChat(page, { theme })
      await say(page, 'show me media')
      // The picture loads lazily, and on this small screen it starts out of view.
      await page.locator('.media-img').first().scrollIntoViewIfNeeded()
      await settle(page)
      await expect(page).toHaveScreenshot(`m-media-${theme}.png`)
    })

    test('menu drawer', async ({ page }) => {
      await openChat(page, { theme })
      await page.getByRole('button', { name: 'More' }).tap()
      await expect(page.getByRole('dialog', { name: 'Menu' })).toBeVisible()
      await page.waitForTimeout(400)
      await expect(page).toHaveScreenshot(`m-menu-${theme}.png`)
    })

    test('settings drawer', async ({ page }) => {
      await openChat(page, { theme })
      await page.keyboard.press('Control+,')
      await expect(page.getByRole('dialog', { name: 'Settings' })).toBeVisible()
      await page.waitForTimeout(400)
      await expect(page).toHaveScreenshot(`m-settings-${theme}.png`)
    })

    test('QR dialog', async ({ page }) => {
      await openChat(page, { theme })
      await say(page, 'links please')
      await page.locator('.link-card').first().click()
      await expect(page.getByRole('dialog', { name: 'Open on your phone' })).toBeVisible()
      await page.waitForTimeout(400)
      await expect(page).toHaveScreenshot(`m-qr-${theme}.png`)
    })

    test('setup', async ({ page }) => {
      await openApp(page, { mock: 'setup', theme })
      await expect(page.getByRole('button', { name: 'Connect' })).toBeInViewport()
      await expect(page).toHaveScreenshot(`m-setup-${theme}.png`)
    })

    test('setting up from a phone', async ({ page }) => {
      await openApp(page, { mock: 'signin', theme })
      await page.getByRole('button', { name: 'Use your phone instead' }).click()
      await expect(page.locator('.phone-code')).toHaveText('K7Q-4MP')
      await expect(page.locator('.phone-qr')).toBeInViewport()
      await expect(page).toHaveScreenshot(`m-phone-${theme}.png`)
    })

    test('lock screen with widgets', async ({ page }) => {
      await openChat(page, { theme, widgets: true })
      await page.evaluate(() => window.dispatchEvent(new Event('lantern:lock')))
      await expect(page.locator('.lock .widget')).toHaveCount(6)
      await page.waitForTimeout(500)
      await expect(page).toHaveScreenshot(`m-lock-${theme}.png`)
    })

    test('offline', async ({ page }) => {
      await openApp(page, { mock: 'offline', theme })
      await expect(page.getByText('Hermes is not answering')).toBeVisible()
      await settle(page)
      await expect(page).toHaveScreenshot(`m-offline-${theme}.png`, { mask: [page.locator('.statusline .msg')] })
    })
  })
}

test('mini, large text', async ({ page }) => {
  await openChat(page, { size: 'large' })
  await settle(page)
  await expect(page).toHaveScreenshot('m-chat-large.png')
})

test('mini, a fresh chat in large text', async ({ page }) => {
  await openApp(page, { mock: 'fresh', size: 'large' })
  await expect(page.getByRole('button', { name: /Back to the earlier chat/ })).toBeVisible()
  await settle(page)
  await expect(page).toHaveScreenshot('m-fresh-large.png')
})

test('mini, compact text', async ({ page }) => {
  await openChat(page, { size: 'compact' })
  await settle(page)
  await expect(page).toHaveScreenshot('m-chat-compact.png')
})

test('the header follows a turn: what Hermes is doing, then its name again', async ({ page }) => {
  await openChat(page)
  await page.locator('textarea').fill('slow one')
  await page.keyboard.press('Enter')
  await expect(page.locator('.minibar.working')).toBeVisible()
  await expect(page.locator('.mb-line1')).not.toHaveText('Hermes')
  await expect(page.locator('.minibar.idle')).toBeVisible({ timeout: 20_000 })
  await expect(page.locator('.mb-line1')).toHaveText('Hermes')
})

test('the profile button opens profiles when conversations are on', async ({ page }) => {
  await openChat(page, { conversations: true })
  await expect(page.locator('.mb-line2')).toHaveText('Main chat')
  await page.locator('button.mb-who').tap()
  await expect(page.getByRole('dialog', { name: 'Profiles and conversations' })).toBeVisible()
})

test.describe('mini portrait', () => {
  test.use({ viewport: { width: 240, height: 320 } })

  test('a fresh chat', async ({ page }) => {
    await openApp(page, { mock: 'fresh' })
    await expect(page.getByRole('button', { name: /Back to the earlier chat/ })).toBeVisible()
    await settle(page)
    await expect(page).toHaveScreenshot('m-portrait-fresh.png')
  })

  test('chat', async ({ page }) => {
    await openChat(page)
    await settle(page)
    await expect(page).toHaveScreenshot('m-portrait-chat.png')
  })

  test('approval', async ({ page }) => {
    await openChat(page)
    await page.locator('textarea').fill('approve this')
    await page.keyboard.press('Enter')
    await expect(page.getByRole('button', { name: 'Allow once' })).toBeInViewport()
    await settle(page)
    await expect(page).toHaveScreenshot('m-portrait-approval.png')
  })

  test('lock screen with widgets', async ({ page }) => {
    await openChat(page, { widgets: true })
    await page.evaluate(() => window.dispatchEvent(new Event('lantern:lock')))
    await expect(page.locator('.lock .widget')).toHaveCount(6)
    await page.waitForTimeout(500)
    await expect(page).toHaveScreenshot('m-portrait-lock.png')
  })

  test('setting up from a phone', async ({ page }) => {
    await openApp(page, { mock: 'signin' })
    await page.getByRole('button', { name: 'Use your phone instead' }).click()
    await expect(page.locator('.phone-code')).toHaveText('K7Q-4MP')
    await expect(page).toHaveScreenshot('m-portrait-phone.png')
  })
})

test('a 5-inch screen keeps its own layouts', async ({ page }) => {
  await openChat(page)
  await expect(page.locator('.minibar')).toBeVisible()
  await page.setViewportSize({ width: 640, height: 360 })
  await expect(page.locator('.presence')).toBeVisible()
  await expect(page.locator('.minibar, .mini-light')).toHaveCount(0)
})
