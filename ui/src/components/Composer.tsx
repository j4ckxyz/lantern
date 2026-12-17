import { useEffect, useLayoutEffect, useRef, useState } from 'preact/hooks'
import { Close, Expand, Reply, Send, Stop } from '../icons'
import { usePress } from '../press'
import type { AppState } from '../protocol/state'
import type { Command } from '../protocol/types'
import { client, toast } from '../ui'
import { loadCommands, Palette, suggest, type Suggestion } from './Palette'

export const composerHandle: { current: HTMLTextAreaElement | null } = { current: null }

/** What a message's menu asks of the message box: a reply to quote, or text to edit. */
export const composerApi: { setText: (t: string) => void; setReply: (r: { id: string; excerpt: string } | null) => void } = {
  setText: () => undefined,
  setReply: () => undefined,
}

export function Composer({ s }: { s: AppState }) {
  const [text, setText] = useState('')
  const [reply, setReply] = useState<{ id: string; excerpt: string } | null>(null)
  const [sendMenu, setSendMenu] = useState(false)
  const ref = useRef<HTMLTextAreaElement>(null)
  useEffect(() => {
    composerHandle.current = ref.current
    composerApi.setText = (t) => {
      setText(t)
      window.setTimeout(() => ref.current?.focus(), 0)
    }
    composerApi.setReply = (r) => {
      setReply(r)
      window.setTimeout(() => ref.current?.focus(), 0)
    }
    return () => {
      composerHandle.current = null
    }
  }, [])
  const sendPress = usePress(() => {
    if (text.trim()) setSendMenu(true)
  })
  useEffect(() => {
    if (!sendMenu) return
    const away = (e: PointerEvent) => {
      const t = e.target as Element | null
      if (!t?.closest('.send-menu, .send')) setSendMenu(false)
    }
    window.addEventListener('pointerdown', away, true)
    return () => window.removeEventListener('pointerdown', away, true)
  }, [sendMenu])
  const ready = s.link === 'ready' && s.socket === 'open'
  const busy = s.turn !== null
  const profile = s.profiles.find((p) => p.name === s.view?.profile)
  const name = profile?.display_name || 'Hermes'

  // "/" starts a Hermes command: the palette offers them, Enter runs one. "//" sends a plain "/".
  const [commands, setCommands] = useState<Command[]>([])
  // The highlighted row belongs to the text it was chosen for, so new text starts again at the top
  // in the same render. (An effect that reset it ran a frame later and could undo an arrow press.)
  const [picked, setPicked] = useState({ text: '', i: 0 })
  const [dismissed, setDismissed] = useState(false)
  const isCommand = text.startsWith('/') && !text.startsWith('//')
  const hasCommands = s.features.commands
  useEffect(() => {
    if (isCommand && ready && hasCommands && s.view) loadCommands(s.view.profile).then(setCommands).catch(() => undefined)
  }, [isCommand, ready, hasCommands, s.view?.profile])
  useEffect(() => {
    if (!isCommand) setDismissed(false)
  }, [text])
  const items: Suggestion[] = isCommand && !dismissed ? suggest(text, commands) || [] : []
  const active = picked.text === text && picked.i < items.length ? picked.i : 0

  const runCommand = async (body: string) => {
    setText('')
    try {
      const r = (await client().request('command', { text: body }, 130_000)) as { prefill?: string; notice?: string }
      if (r.prefill) setText(r.prefill)
      if (r.notice) toast(r.notice, 'info')
    } catch (e) {
      setText(body)
      toast((e as Error).message)
    }
  }

  const pick = (item: Suggestion) => {
    if (item.runs) void runCommand(item.fill)
    else {
      setText(item.fill)
      ref.current?.focus()
    }
  }

  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${el.scrollHeight}px`
  }, [text])

  const send = async (length?: 'full') => {
    setSendMenu(false)
    let body = text.trim()
    if (!body || !ready) return
    if (body.startsWith('/') && !body.startsWith('//')) return runCommand(body)
    if (body.startsWith('//')) body = body.slice(1)
    const typed = body
    if (reply) body = `> ${reply.excerpt}\n\n${body}`
    setText('')
    setReply(null)
    try {
      await client().request('send', { text: body, ...(length ? { length } : {}) })
    } catch (e) {
      setText(typed)
      toast((e as Error).message)
    }
  }

  const stop = () => client().fire('stop')

  return (
    <>
    <Palette items={items} active={active} onPick={pick} />
    {reply ? (
      <div class="reply-chip">
        <Reply size={16} />
        <span>
          Replying to <q>{reply.excerpt}</q>
        </span>
        <button class="chip-x" onClick={() => setReply(null)} aria-label="Not a reply after all">
          <Close size={16} />
        </button>
      </div>
    ) : null}
    {sendMenu ? (
      <div class="send-menu" role="menu" aria-label="Send">
        <button role="menuitem" class="menu-item" onClick={() => void send('full')}>
          <Expand />
          <span>
            Send for a full answer
            <small>Hermes answers at full length this time</small>
          </span>
        </button>
        <button role="menuitem" class="menu-item" onClick={() => void send()}>
          <Send />
          <span>
            Send
            <small>{s.settings.short_replies ? 'A short answer, as usual on the desk' : 'As usual'}</small>
          </span>
        </button>
      </div>
    ) : null}
    <div class="composer">
      <textarea
        ref={ref}
        rows={1}
        value={text}
        placeholder={ready ? `Message ${name}` : 'Waiting for Hermes'}
        aria-label={`Message ${name}`}
        onInput={(e) => setText((e.target as HTMLTextAreaElement).value)}
        onKeyDown={(e) => {
          if (items.length && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) {
            e.preventDefault()
            setPicked({ text, i: (active + (e.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length })
            return
          }
          if (items.length && e.key === 'Tab') {
            e.preventDefault()
            setText(items[active].fill)
            return
          }
          if (items.length && e.key === 'Escape') {
            e.preventDefault()
            e.stopPropagation()
            setDismissed(true)
            return
          }
          if (e.key === 'Escape' && (sendMenu || reply)) {
            e.preventDefault()
            e.stopPropagation()
            if (sendMenu) setSendMenu(false)
            else setReply(null)
            return
          }
          if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !isCommand) {
            e.preventDefault() // Ctrl+Enter: the keyboard's way of holding Send
            if (!busy) void send('full')
            return
          }
          if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
            e.preventDefault()
            const item = items[active]
            if (item && text.trim() !== item.fill.trim()) pick(item)
            else if (!busy || isCommand) void send()
          } else if (e.key === 'ArrowUp' && !text) {
            // Bring back the last thing you sent, to fix or resend it.
            const last = [...(s.view?.messages || [])].reverse().find((m) => m.role === 'user')
            if (last) {
              e.preventDefault()
              setText(last.text)
            }
          }
        }}
      />
      {busy && !text.trim() ? (
        <button class="send stop" onClick={stop} aria-label="Stop">
          <Stop size={20} />
        </button>
      ) : (
        <button
          class="send"
          disabled={!ready || !text.trim() || (busy && !isCommand)}
          onClick={() => void send()}
          aria-label={isCommand ? 'Run command' : 'Send'}
          title="Send (hold or right-click for a full answer)"
          {...sendPress}
        >
          <Send size={22} />
        </button>
      )}
    </div>
    </>
  )
}
