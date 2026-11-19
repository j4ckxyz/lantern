import { useState } from 'preact/hooks'
import { clock } from '../format'
import { Speaker, Stop } from '../icons'
import { extractLinks } from '../markdown'
import type { Message } from '../protocol/types'
import { client, overlays, run } from '../ui'
import { usePress } from '../press'
import { speech } from '../audio/speech'
import { LinkCard } from './LinkCard'
import { Markdown } from './Markdown'
import { MediaList } from './Media'
import { adoptPacer, PacedText } from './Live'

/** Your emoji and Hermes's under a message; tapping your own takes it back. */
function Reactions({ m }: { m: Message }) {
  if (!m.reactions?.length) return null
  return (
    <div class="reactions">
      {m.reactions.map((r, i) => (
        <button
          key={`${r.emoji}-${r.author}-${i}`}
          class={`reaction ${r.author}`}
          disabled={r.author !== 'you'}
          onClick={() => void run('react', { message_id: m.id, emoji: r.emoji })}
          aria-label={r.author === 'you' ? `Your ${r.emoji}. Tap to take it back` : `Hermes reacted ${r.emoji}`}
        >
          {r.emoji}
          {r.author === 'hermes' ? <small>Hermes</small> : null}
        </button>
      ))}
    </div>
  )
}

/** "> quoted" lines at the start of your message (a reply), drawn as a quote. */
function splitQuote(text: string): [string, string] {
  const lines = text.split('\n')
  let i = 0
  while (i < lines.length && lines[i].startsWith('> ')) i++
  if (!i) return ['', text]
  return [lines.slice(0, i).map((l) => l.slice(2)).join(' '), lines.slice(i).join('\n').trim()]
}

export function UserMessage({ m }: { m: Message }) {
  const press = usePress(() => overlays.open({ kind: 'message', id: m.id }))
  const [quote, body] = splitQuote(m.text)
  return (
    <div class="msg-user" data-msg={m.id}>
      <div class="bubble" {...press}>
        {quote ? <div class="bubble-quote">{quote}</div> : null}
        {body}
        <MediaList media={m.media} />
      </div>
      <Reactions m={m} />
    </div>
  )
}

function CommandResult({ m }: { m: Message }) {
  return (
    <article class="msg-command" data-msg={m.id}>
      <div class="cmd-head">
        <span class="cmd-name">{m.command}</span>
        <time>{clock(m.ts)}</time>
      </div>
      <pre class="cmd-out">{m.text}</pre>
    </article>
  )
}

export function AgentMessage({ m, pacing, speaking, canSpeak = true }: { m: Message; pacing: boolean; speaking: boolean; canSpeak?: boolean }) {
  if (m.command) return <CommandResult m={m} />
  return <AgentReply m={m} pacing={pacing} speaking={speaking} canSpeak={canSpeak} />
}

function AgentReply({ m, pacing, speaking, canSpeak }: { m: Message; pacing: boolean; speaking: boolean; canSpeak: boolean }) {
  const [pacer] = useState(() => (pacing ? adoptPacer() : null))
  const [typing, setTyping] = useState(pacing)
  const links = !m.interim && !typing ? extractLinks(m.text) : []

  const speak = () => {
    if (speaking) {
      client().fire('speak.stop')
      speech.stop()
    } else {
      speech.prime()
      void run('speak', { message_id: m.id })
    }
  }

  const press = usePress(() => {
    if (!typing) overlays.open({ kind: 'message', id: m.id })
  })
  return (
    <article class={`msg-agent${m.interim ? ' interim' : ''}`} data-msg={m.id} {...press}>
      {m.voice ? (
        <div class="voice-tag">
          <Speaker size={16} /> Voice reply
        </div>
      ) : null}
      {typing && pacer ? <PacedText text={m.text} pacer={pacer} onDone={() => setTyping(false)} /> : m.text ? <Markdown text={m.text} class={m.interim ? 'interim' : ''} /> : null}
      {m.error ? (
        <div class="failure">
          <strong>Something went wrong</strong>
          {m.error}
        </div>
      ) : null}
      {!typing ? <MediaList media={m.media} /> : null}
      {links.length ? (
        <div class="links">
          {links.map((u) => (
            <LinkCard key={u} url={u} />
          ))}
        </div>
      ) : null}
      {!typing ? <Reactions m={m} /> : null}
      {!m.interim && !typing ? (
        <div class="msg-meta">
          {canSpeak || speaking ? (
            <button class={`icon-btn${speaking ? ' on' : ''}`} onClick={speak} aria-label={speaking ? 'Stop reading aloud' : 'Read aloud'}>
              {speaking ? <Stop size={18} /> : <Speaker size={19} />}
            </button>
          ) : null}
          <time>{clock(m.ts)}</time>
        </div>
      ) : null}
    </article>
  )
}
