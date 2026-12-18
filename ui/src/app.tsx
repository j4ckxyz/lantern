import { useEffect, useRef, useState } from 'preact/hooks'
import { speech } from './audio/speech'
import { ChatView, chatHandle } from './components/ChatView'
import { Composer, composerHandle } from './components/Composer'
import { SetupScreen, SigninScreen, Splash } from './components/Gate'
import { ImageViewer } from './components/ImageViewer'
import { PromptCard } from './components/PromptCard'
import { EarlierSheet, MenuSheet, MessageMenu, ProfilesSheet, QrSheet, SettingsSheet, ShortcutsSheet } from './components/Sheets'
import { StatusLine } from './components/StatusLine'
import { Toasts } from './components/Toasts'
import { LockScreen } from './components/LockScreen'
import { TopBar } from './components/TopBar'
import { MiniBar, Presence } from './components/Presence'
import type { AppState } from './protocol/state'
import type { Settings } from './protocol/types'
import { client, overlays, run, useApp, useLayout, useOverlays, type Overlay } from './ui'

/** Light by day (07:00 to 19:00) when the theme follows the time of day. */
export function effectiveTheme(theme: Settings['theme'], now = new Date()): 'dark' | 'light' {
  if (theme !== 'auto') return theme
  const h = now.getHours()
  return h >= 7 && h < 19 ? 'light' : 'dark'
}

function useLook(s: AppState) {
  const [tick, setTick] = useState(0)
  useEffect(() => {
    if (s.settings.theme !== 'auto') return
    const t = window.setInterval(() => setTick((n) => n + 1), 60_000)
    return () => window.clearInterval(t)
  }, [s.settings.theme])
  useEffect(() => {
    const root = document.documentElement
    root.dataset.theme = effectiveTheme(s.settings.theme)
    root.dataset.textSize = s.settings.text_size
  }, [s.settings.theme, s.settings.text_size, tick])
  // The desk's colours (its look, or Hermes's over it; already checked by the service): the accent everywhere, the background
  // and the state light only in the dark theme, so the screen still meets the black glass.
  useEffect(() => {
    const style = document.documentElement.style
    const dark = effectiveTheme(s.settings.theme) === 'dark'
    const t = s.theme || {}
    const set = (name: string, value: string | undefined) => (value ? style.setProperty(name, value) : style.removeProperty(name))
    set('--accent', t.accent)
    set('--accent-fill', t.accent)
    set('--on-accent', t.on_accent)
    set('--accent-soft', t.accent ? `${t.accent}29` : undefined)
    set('--bg', dark ? t.background : undefined)
    set('--aura-idle', dark ? rgb(t.aura?.idle) : undefined)
    set('--aura-work', dark ? rgb(t.aura?.working) : undefined)
    set('--aura-wait', dark ? rgb(t.aura?.waiting) : undefined)
  }, [s.theme, s.settings.theme, tick])
  // The font setting: a typeface installed on the desk. The service checked the name; it goes
  // into CSS, so it is checked again here. Lantern's own follow, for any letter it lacks.
  useEffect(() => {
    const font = s.settings.font
    const style = document.documentElement.style
    if (typeof font === 'string' && /^[A-Za-z0-9][A-Za-z0-9 ._-]{0,63}$/.test(font)) {
      style.setProperty('--font', `"${font}", 'Inter', system-ui, sans-serif`)
    } else {
      style.removeProperty('--font')
    }
  }, [s.settings.font])
  useEffect(() => speech.setVolume(s.settings.speech_volume), [s.settings.speech_volume])
}

/** "#3fb6ff" as "63, 182, 255", for the aura's rgba() layers. */
function rgb(hex?: string): string | undefined {
  const m = hex && /^#([0-9a-f]{6})$/i.exec(hex)
  if (!m) return undefined
  const n = parseInt(m[1], 16)
  return `${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}`
}

/** The lock screen: after a while without use (and nothing going on), or when asked from the menu. */
function useLock(s: AppState, overlayOpen: boolean) {
  const [locked, setLocked] = useState(false)
  const shown = useRef(false)
  shown.current = locked // set while drawing, so it is true as soon as the lock screen is there
  const last = useRef(Date.now())
  const after = s.settings.lock_after_s
  const quiet = s.link === 'ready' && !s.turn && !s.prompt && !overlayOpen
  useEffect(() => {
    const touched = (e: Event) => {
      last.current = Date.now()
      // A key wakes the desk and still goes where it would have (the message box). This listener
      // is always there, so a key pressed the moment the lock screen appears counts too.
      if (e.type === 'keydown' && shown.current) setLocked(false)
    }
    const lockNow = () => setLocked(true)
    window.addEventListener('pointerdown', touched, { capture: true, passive: true })
    window.addEventListener('keydown', touched, { capture: true })
    window.addEventListener('wheel', touched, { capture: true, passive: true })
    window.addEventListener('lantern:lock', lockNow)
    return () => {
      window.removeEventListener('pointerdown', touched, { capture: true })
      window.removeEventListener('keydown', touched, { capture: true })
      window.removeEventListener('wheel', touched, { capture: true })
      window.removeEventListener('lantern:lock', lockNow)
    }
  }, [])
  useEffect(() => {
    if (!after || locked || !quiet) return
    const t = window.setInterval(() => {
      if (Date.now() - last.current >= after * 1000) setLocked(true)
    }, 1000)
    return () => window.clearInterval(t)
  }, [after, locked, quiet])
  // Something that needs the person (a question or an approval) brings the conversation back.
  useEffect(() => {
    if (s.prompt) setLocked(false)
  }, [s.prompt?.id])
  useEffect(() => {
    if (s.hello) client().fire('screen', { view: locked ? 'lock' : 'chat' })
  }, [locked, s.hello])
  const wake = () => {
    last.current = Date.now()
    setLocked(false)
  }
  return { locked, wake }
}

function isTyping(el: Element | null): boolean {
  return !!el && (el.tagName === 'TEXTAREA' || (el.tagName === 'INPUT' && (el as HTMLInputElement).type !== 'checkbox'))
}

function useKeys() {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // The state as it is now, not as it was when this effect last ran: effects run a frame after
      // a render, and Esc pressed as Stop appears would otherwise not know a turn had started.
      const s = client().store.state
      const top = overlays.top
      const mod = e.ctrlKey || e.metaKey
      if (e.key === 'Escape') {
        if (top) overlays.close()
        else if (s.turn) client().fire('stop')
        e.preventDefault()
        return
      }
      const full = s.settings.conversations
      // Chromium keeps Ctrl+N for itself in some modes, so Alt+N does the same. Without side chats,
      // a new chat is the main chat's next one.
      if ((mod || e.altKey) && e.key.toLowerCase() === 'n') {
        e.preventDefault()
        overlays.closeAll()
        if (s.link === 'ready') void run('chat.new', full ? {} : { main: true })
        return
      }
      if (mod && e.key.toLowerCase() === 'o') {
        e.preventDefault()
        overlays.open({ kind: 'earlier' })
        return
      }
      if (full && mod && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        overlays.open({ kind: 'profiles' })
        return
      }
      if (mod && e.key === ',') {
        e.preventDefault()
        overlays.open({ kind: 'settings' })
        return
      }
      if (top) return
      if (mod && (e.key === 'ArrowUp' || e.key === 'ArrowDown')) {
        e.preventDefault()
        chatHandle.current?.jump(e.key === 'ArrowUp' ? -1 : 1)
        return
      }
      if (e.key === 'PageUp' || e.key === 'PageDown') {
        e.preventDefault()
        chatHandle.current?.page(e.key === 'PageUp' ? -1 : 1)
        return
      }
      if (mod && e.key === 'End') {
        chatHandle.current?.toEnd()
        return
      }
      if (e.key === '?' && !isTyping(document.activeElement)) {
        e.preventDefault()
        overlays.open({ kind: 'shortcuts' })
        return
      }
      // A question or approval is on screen (and in landscape it hides the message box): typing goes
      // to its answer box if it has one, and never anywhere that could answer it by accident.
      if (s.prompt) {
        const answer = document.querySelector<HTMLInputElement>('.prompt-free input')
        if (answer && !mod && !e.altKey && e.key.length === 1 && !isTyping(document.activeElement)) {
          e.preventDefault()
          answer.focus()
          answer.setRangeText(e.key, answer.selectionStart ?? answer.value.length, answer.selectionEnd ?? answer.value.length, 'end')
          answer.dispatchEvent(new Event('input', { bubbles: true }))
        }
        return
      }
      // Typing anywhere goes into the message box, keystroke included.
      const box = composerHandle.current
      if (box && !mod && !e.altKey && e.key.length === 1 && !isTyping(document.activeElement)) {
        e.preventDefault()
        box.focus()
        box.setRangeText(e.key, box.selectionStart, box.selectionEnd, 'end')
        box.dispatchEvent(new Event('input', { bubbles: true }))
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])
}

function OverlayView({ o, s }: { o: Overlay; s: AppState }) {
  switch (o.kind) {
    case 'profiles':
      return <ProfilesSheet s={s} initial={o.profile} />
    case 'menu':
      return <MenuSheet s={s} />
    case 'settings':
      return <SettingsSheet s={s} />
    case 'shortcuts':
      return <ShortcutsSheet s={s} />
    case 'earlier':
      return <EarlierSheet s={s} />
    case 'message':
      return <MessageMenu s={s} id={o.id} />
    case 'qr':
      return <QrSheet url={o.url} title={o.title} hint={o.hint} />
    case 'image':
      return <ImageViewer src={o.src} alt={o.alt} />
  }
}

export function App() {
  const s = useApp()
  const stack = useOverlays()
  const [changingAddress, setChangingAddress] = useState(false)
  const lock = useLock(s, stack.length > 0)
  const layout = useLayout()
  const side = layout === 'landscape'
  const mini = layout === 'mini'
  useLook(s)
  useEffect(() => {
    const root = document.documentElement
    root.dataset.layout = layout
  }, [layout])
  useKeys()
  useEffect(() => {
    if (s.link !== 'signin') setChangingAddress(false)
  }, [s.link])

  if (!s.hello) return <Splash />

  if (s.link === 'setup' || (s.link === 'signin' && changingAddress)) {
    return (
      <>
        <SetupScreen s={s} onCancel={changingAddress ? () => setChangingAddress(false) : undefined} />
        <Toasts notices={s.notices} />
      </>
    )
  }
  if (s.link === 'signin') {
    return (
      <>
        <SigninScreen s={s} onChangeAddress={() => setChangingAddress(true)} />
        <Toasts notices={s.notices} />
      </>
    )
  }

  return (
    <div class="app">
      {side ? <Presence s={s} /> : mini ? <MiniBar s={s} /> : <TopBar s={s} />}
      <div class="main">
        {side ? null : <StatusLine s={s} />}
        <ChatView s={s} />
        <div class={s.prompt ? 'dock has-prompt' : 'dock'}>
          {s.prompt ? <PromptCard key={s.prompt.id} prompt={s.prompt} /> : null}
          <Composer s={s} />
        </div>
      </div>
      {stack.map((o, i) => (
        <OverlayView key={`${o.kind}-${i}`} o={o} s={s} />
      ))}
      {lock.locked ? <LockScreen s={s} onWake={lock.wake} /> : null}
      <Toasts notices={s.notices} />
    </div>
  )
}
