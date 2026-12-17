// Records the desk's demo videos and screenshots at the panel's real size (1280x720, landscape).
//
//   npm run build && PORT=8790 node mock/server.mjs &
//   node demo/record.mjs [scene ...]          # all scenes, or the ones named
//
// LANTERN_DEMO_URL points it somewhere else (default http://127.0.0.1:8790/?t=dev); LANTERN_DEMO_OUT
// is where the .mp4 and .png files go (default demo/out). ffmpeg turns the frames into H.264.
import { chromium } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { mkdirSync, rmSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'

const BASE = process.env.LANTERN_DEMO_URL || 'http://127.0.0.1:8790/?t=dev'
const OUT = resolve(process.env.LANTERN_DEMO_OUT || 'demo/out')
mkdirSync(OUT, { recursive: true })

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

/** A soft dot where a finger or the mouse is, since a recording has no pointer of its own. */
const FINGER = () => {
  const style = document.createElement('style')
  style.textContent = `
    #demo-finger { position: fixed; z-index: 99999; width: 34px; height: 34px; margin: -17px 0 0 -17px;
      border-radius: 50%; background: rgba(255,255,255,.28); border: 2px solid rgba(255,255,255,.75);
      box-shadow: 0 0 0 1px rgba(0,0,0,.4); pointer-events: none; opacity: 0; transition: opacity .15s, transform .15s; }
    #demo-finger.on { opacity: 1 }
    #demo-finger.down { transform: scale(.78); background: rgba(255,255,255,.45) }
    #demo-finger.hold::after { content: ''; position: absolute; inset: -8px; border-radius: 50%;
      border: 2px solid rgba(255,255,255,.6); animation: demo-ring .48s ease-out forwards }
    @keyframes demo-ring { from { transform: scale(.6); opacity: .9 } to { transform: scale(1.25); opacity: 0 } }`
  const put = () => {
    if (document.getElementById('demo-finger')) return
    document.head.appendChild(style)
    const f = document.createElement('div')
    f.id = 'demo-finger'
    document.documentElement.appendChild(f)
  }
  if (document.body) put()
  else document.addEventListener('DOMContentLoaded', put)
}

/** The same fixed date as the screenshot tests, so the clock reads 10:30 on 19 November 2026. */
const PIN_DATE = () => {
  const Real = Date
  const offset = Real.UTC(2026, 10, 19, 10, 30, 30) - Real.now()
  class Shifted extends Real {
    constructor(...args) {
      if (args.length) super(...args)
      else super(Real.now() + offset)
    }
    static now() {
      return Real.now() + offset
    }
  }
  globalThis.Date = Shifted
}

async function finger(page, x, y, cls) {
  await page.evaluate(({ x, y, cls }) => {
    const f = document.getElementById('demo-finger')
    if (!f) return
    f.style.left = `${x}px`
    f.style.top = `${y}px`
    f.className = cls
  }, { x, y, cls })
}

async function centre(locator, dy = null) {
  const b = await locator.boundingBox()
  return { x: b.x + b.width / 2, y: b.y + (dy === null ? b.height / 2 : Math.min(b.height / 2, dy)) }
}

async function tap(page, locator) {
  const { x, y } = await centre(locator)
  await finger(page, x, y, 'on')
  await sleep(250)
  await finger(page, x, y, 'on down')
  await locator.click()
  await sleep(120)
  await finger(page, x, y, 'on')
  await sleep(250)
  await finger(page, x, y, '')
}

/** A finger held down: the desk's long press (480 ms). */
async function hold(page, locator) {
  const { x, y } = await centre(locator, 24)
  await finger(page, x, y, 'on')
  await sleep(300)
  await finger(page, x, y, 'on down hold')
  const at = { clientX: x, clientY: y, pointerType: 'touch', isPrimary: true, bubbles: true }
  await locator.dispatchEvent('pointerdown', at)
  // Like a person: keep holding until the menu shows (recording slows the page's timers down).
  await sleep(500)
  await page.locator('[role=dialog], .send-menu').first().waitFor({ timeout: 4000 }).catch(() => undefined)
  await sleep(150)
  await locator.dispatchEvent('pointerup', at)
  await finger(page, x, y, 'on')
  await sleep(200)
  await finger(page, x, y, '')
}

/** The mouse's way: a right-click. */
async function rightClick(page, locator) {
  const { x, y } = await centre(locator, 24)
  await page.mouse.move(x, y, { steps: 8 })
  await finger(page, x, y, 'on')
  await sleep(300)
  await finger(page, x, y, 'on down')
  await page.mouse.click(x, y, { button: 'right' })
  await sleep(150)
  await finger(page, x, y, '')
}

async function type(page, text) {
  await page.locator('textarea').click()
  await page.keyboard.type(text, { delay: 55 })
  await sleep(300)
}

/** Waits for Hermes to finish and the reply to finish typing itself out. */
async function answered(page) {
  await page.locator('.send.stop').waitFor({ timeout: 3000 }).catch(() => undefined)
  await page.locator('.send.stop').waitFor({ state: 'detached', timeout: 30_000 })
  await page.locator('.msg-agent').last().locator('.msg-meta').waitFor({ timeout: 30_000 })
  await sleep(700)
}

async function shot(page, name) {
  await page.screenshot({ path: join(OUT, `${name}.png`) })
}

// -- scenes ------------------------------------------------------------------------------------

const SCENES = {
  /** Short on the desk by default; hold Send (or Ctrl+Enter) for the full answer. */
  async 'short-and-full'(page) {
    await sleep(800)
    await type(page, 'What have I got on this weekend?')
    await page.keyboard.press('Enter')
    await answered(page)
    await shot(page, 'short-reply')
    await sleep(1200)
    await type(page, 'And the whole weekend plan?')
    await hold(page, page.locator('.send'))
    await page.locator('.send-menu').waitFor()
    await sleep(900)
    await shot(page, 'send-menu')
    await tap(page, page.getByRole('menuitem', { name: /Send for a full answer/ }))
    await answered(page)
    await sleep(1500)
    await shot(page, 'full-reply')
  },

  /** Hold a reply: react with an emoji (sent back to Hermes), or ask for the longer version. */
  async 'message-menu'(page) {
    await sleep(800)
    await type(page, 'How do I set up the Touch Display 2?')
    await page.keyboard.press('Enter')
    await answered(page)
    await sleep(800)
    const reply = page.locator('.msg-agent').last()
    await hold(page, reply)
    await page.getByRole('dialog').waitFor()
    await sleep(1000)
    await shot(page, 'message-menu')
    await tap(page, page.getByRole('button', { name: '👍' }).first())
    await sleep(1400)
    await shot(page, 'reaction')
    await rightClick(page, reply)
    await page.getByRole('dialog').waitFor()
    await sleep(900)
    await tap(page, page.getByRole('button', { name: /Longer answer/ }))
    await answered(page)
    await sleep(1500)
    await shot(page, 'longer-answer')
  },

  /** Reply to a message with a quote, and edit one of yours to send it again. */
  async 'reply-and-edit'(page) {
    await sleep(800)
    await hold(page, page.locator('.msg-agent').last())
    await page.getByRole('dialog').waitFor()
    await sleep(700)
    await tap(page, page.getByRole('button', { name: /^Reply/ }))
    await sleep(600)
    await page.keyboard.type('Move the driving lesson to 17:00', { delay: 55 })
    await sleep(500)
    await shot(page, 'reply-chip')
    await page.keyboard.press('Enter')
    await answered(page)
    await sleep(1000)
    await shot(page, 'reply-quote')
    const mine = page.locator('.msg-user .bubble').last()
    await mine.scrollIntoViewIfNeeded()
    await sleep(400)
    await hold(page, mine)
    await page.getByRole('dialog').waitFor()
    await sleep(700)
    await tap(page, page.getByRole('button', { name: /Edit and send again/ }))
    await sleep(500)
    await page.keyboard.press('End')
    await page.keyboard.type(' if Sam can make it', { delay: 55 })
    await sleep(500)
    await page.keyboard.press('Enter')
    await answered(page)
    await sleep(1200)
  },

  /** Hermes uses the desk's own MCP tools: widgets on the lock screen, then new colours. */
  async 'hermes-tools'(page) {
    await sleep(800)
    await type(page, 'Put the weather, two clocks and my inbox on the lock screen')
    await page.keyboard.press('Enter')
    await page.waitForFunction(() => document.body.innerText.includes('Setting up the lock screen'), null, { timeout: 10_000 })
    await sleep(300)
    await shot(page, 'hermes-tools-working')
    await answered(page)
    await sleep(800)
    await tap(page, page.getByRole('button', { name: 'More' }))
    await sleep(500)
    await tap(page, page.getByRole('button', { name: 'Lock screen' }))
    await page.locator('.lock').waitFor()
    await sleep(2500)
    await shot(page, 'lock-widgets')
    await tap(page, page.locator('.lock'))
    await sleep(800)
    await type(page, 'Change the colours to something green')
    await page.keyboard.press('Enter')
    await answered(page)
    await sleep(1500)
    await shot(page, 'theme-forest')
    await tap(page, page.getByRole('button', { name: 'More' }))
    await sleep(400)
    await tap(page, page.getByRole('button', { name: 'Lock screen' }))
    await sleep(2500)
    await shot(page, 'lock-forest')
  },

  /** Thinking: a soft animation and the tools Hermes is using, with its reasoning kept out of the way. */
  async thinking(page) {
    await sleep(800)
    await type(page, 'Is it dry enough to plant tomorrow? Take it slow')
    await page.keyboard.press('Enter')
    await sleep(700)
    await shot(page, 'thinking')
    await sleep(1600)
    await shot(page, 'thinking-tools')
    await answered(page)
    await sleep(1500)
  },

  /** Every one of Hermes's slash commands, from the message box. */
  async commands(page) {
    await sleep(800)
    await page.locator('textarea').click()
    await page.keyboard.type('/', { delay: 80 })
    await page.getByRole('listbox', { name: 'Hermes commands' }).waitFor()
    await sleep(1200)
    await shot(page, 'commands')
    await page.keyboard.type('us', { delay: 120 })
    await sleep(700)
    await page.keyboard.press('Enter')
    await page.locator('.msg-command').last().waitFor()
    await sleep(1500)
    await shot(page, 'command-usage')
    await page.keyboard.type('/pers', { delay: 100 })
    await sleep(500)
    await page.keyboard.press('Tab')
    await sleep(700)
    await page.keyboard.press('ArrowDown')
    await sleep(400)
    await page.keyboard.press('Enter')
    await sleep(1800)
  },

  /** Keyboard and mouse: Ctrl+Enter for a full answer, Up to bring back the last message, the shortcuts sheet. */
  async keyboard(page) {
    await sleep(800)
    await type(page, 'Remind me what we said about the display, at full length')
    await page.keyboard.press('Control+Enter')
    await answered(page)
    await sleep(800)
    await page.keyboard.press('ArrowUp')
    await sleep(1000)
    await page.keyboard.press('Control+a')
    await page.keyboard.press('Backspace')
    await page.locator('textarea').blur()
    await page.keyboard.press('?')
    await sleep(1800)
    await shot(page, 'shortcuts')
    await page.keyboard.press('Escape')
    await sleep(400)
    await page.keyboard.press('Control+,')
    await sleep(800)
    await page.mouse.move(180, 220, { steps: 6 })
    const replies = page.getByRole('heading', { name: 'Replies' })
    for (let i = 0; i < 20 && ((await replies.boundingBox())?.y ?? 0) > 70; i++) {
      await page.mouse.wheel(0, 60)
      await sleep(70)
    }
    await sleep(1200)
    await shot(page, 'settings-replies')
    for (let i = 0; i < 8; i++) {
      await page.mouse.wheel(0, 60)
      await sleep(70)
    }
    await sleep(1000)
    await page.keyboard.press('Escape')
    await sleep(600)
  },

  /** Setting the desk up from a phone: a QR code and a short code. */
  async 'phone-setup'(page) {
    await sleep(1000)
    await shot(page, 'setup')
    await tap(page, page.getByRole('button', { name: 'Use your phone instead' }))
    await page.locator('.phone .qr-code').waitFor()
    await sleep(2500)
    await shot(page, 'phone-setup')
    await tap(page, page.getByRole('button', { name: 'Type it here instead' }))
    await sleep(500)
    await page.getByLabel('Address').click()
    await page.keyboard.type('hermes-box:9119', { delay: 70 })
    await sleep(1800)
  },
}

const QUERY = { 'phone-setup': 'mock=setup' }

/** A caption across the top for a moment, to say what is being shown. */
async function caption(page, text, ms = 2600) {
  await page.evaluate(({ text, ms }) => {
    const c = document.createElement('div')
    c.textContent = text
    c.style.cssText = 'position:fixed;top:10px;left:50%;transform:translateX(-50%);z-index:99998;padding:6px 14px;' +
      'border-radius:999px;background:rgba(20,22,40,.92);color:#fff;font:600 12px Inter,sans-serif;' +
      'border:1px solid rgba(255,255,255,.18);pointer-events:none;transition:opacity .3s;white-space:nowrap'
    document.documentElement.appendChild(c)
    setTimeout(() => (c.style.opacity = '0'), ms)
    setTimeout(() => c.remove(), ms + 400)
  }, { text, ms })
}

/** The real service on Raspberry Pi OS (arm64, under qemu) with the stand-in Hermes: LANTERN_DEMO_URL set to it. */
SCENES['pi-real-stack'] = async (page) => {
  await caption(page, 'The real service on Raspberry Pi OS, arm64 (emulated)', 3200)
  await sleep(3400)
  await type(page, 'Anything long I should know about this week?')
  await page.keyboard.press('Enter')
  await answered(page)
  await sleep(900)
  await shot(page, 'pi-short-reply')
  const reply = page.locator('.msg-agent').last()
  await hold(page, reply)
  await sleep(700)
  await tap(page, page.getByRole('button', { name: 'React 👍' }))
  await sleep(1200)
  await rightClick(page, reply)
  await sleep(700)
  await tap(page, page.getByRole('button', { name: /Longer answer/ }))
  await answered(page)
  await sleep(1500)
  await shot(page, 'pi-longer-answer')
  await caption(page, 'Hermes calls the desk\'s MCP tools')
  await type(page, 'Put my inbox and two clocks on the lock screen')
  await page.keyboard.press('Enter')
  await answered(page)
  await sleep(800)
  await tap(page, page.getByRole('button', { name: 'More' }))
  await sleep(400)
  await tap(page, page.getByRole('button', { name: 'Lock screen' }))
  await page.locator('.lock').waitFor()
  await sleep(3000)
  await shot(page, 'pi-lock-screen')
}

// -- recording ---------------------------------------------------------------------------------

async function record(browser, name) {
  const context = await browser.newContext({ viewport: { width: 640, height: 360 }, deviceScaleFactor: 2, hasTouch: false })
  const page = await context.newPage()
  if (!process.env.LANTERN_DEMO_URL) await page.addInitScript(PIN_DATE) // the real service keeps real time
  await page.addInitScript(FINGER)
  const frames = join(OUT, `.frames-${name}`)
  rmSync(frames, { recursive: true, force: true })
  mkdirSync(frames)
  const url = BASE + (QUERY[name] ? `&${QUERY[name]}` : '')
  await page.goto(url)
  await page.evaluate(() => document.fonts.ready)
  await sleep(500)

  // Chromium's screencast ignores the device scale, so frames are taken as device-pixel
  // screenshots in a loop instead (about 20 a second), each stamped with when it was taken.
  const cdp = await context.newCDPSession(page)
  const list = []
  let recording = true
  const loop = (async () => {
    while (recording) {
      const t = Date.now() / 1000
      try {
        const { data } = await cdp.send('Page.captureScreenshot', { format: 'jpeg', quality: 90 })
        const file = join(frames, `${String(list.length).padStart(5, '0')}.jpg`)
        writeFileSync(file, Buffer.from(data, 'base64'))
        list.push({ file, t })
      } catch {
        await sleep(20)
      }
    }
  })()
  const began = Date.now() / 1000
  try {
    await SCENES[name](page)
  } catch (e) {
    await page.screenshot({ path: join(OUT, `failed-${name}.png`) }).catch(() => undefined)
    throw e
  } finally {
    await sleep(600)
    recording = false
    await loop
  }
  const ended = Date.now() / 1000
  await context.close()

  // The screencast sends a frame only when something changes, so each frame lasts until the next.
  if (!list.length) throw new Error(`${name}: no frames`)
  const lines = []
  list.forEach((f, i) => {
    const next = i + 1 < list.length ? list[i + 1].t : Math.max(ended, list[i].t + 0.05)
    lines.push(`file '${f.file}'`, `duration ${Math.max(0.001, next - f.t).toFixed(4)}`)
  })
  lines.push(`file '${list[list.length - 1].file}'`)
  const concat = join(frames, 'list.txt')
  writeFileSync(concat, lines.join('\n') + '\n')
  const mp4 = join(OUT, `${name}.mp4`)
  execFileSync('ffmpeg', ['-y', '-loglevel', 'error', '-f', 'concat', '-safe', '0', '-i', concat,
    '-vf', 'fps=30,scale=1280:720:flags=lanczos,format=yuv420p', '-c:v', 'libx264', '-crf', '18', '-preset', 'slow',
    '-movflags', '+faststart', mp4])
  rmSync(frames, { recursive: true, force: true })
  console.log(`${name}: ${mp4} (${(ended - began).toFixed(1)} s, ${list.length} frames)`)
}

const wanted = process.argv.slice(2)
const names = wanted.length ? wanted : Object.keys(SCENES)
const browser = await chromium.launch()
try {
  for (const name of names) {
    if (!SCENES[name]) throw new Error(`no scene called ${name}; there are ${Object.keys(SCENES).join(', ')}`)
    await record(browser, name)
  }
} finally {
  await browser.close()
}
