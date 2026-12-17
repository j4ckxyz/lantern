// The desk at rest: a large clock and the widgets Hermes has put here. Any touch, click or key
// brings the conversation back (a key goes straight into the message box).
import { useEffect, useState } from 'preact/hooks'
import type { AppState } from '../protocol/state'
import { Avatar } from './Avatar'
import { WidgetCard } from './Widgets'

const timeFmt = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit' })
const dayFmt = new Intl.DateTimeFormat('en-GB', { weekday: 'long' })
const dateFmt = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'long' })

export function LockScreen({ s, onWake }: { s: AppState; onWake: () => void }) {
  const [now, setNow] = useState(() => new Date())
  useEffect(() => {
    const t = window.setInterval(() => setNow(new Date()), 10_000)
    return () => window.clearInterval(t)
  }, [])
  const profile = s.profiles.find((p) => p.name === s.view?.profile) || s.profiles.find((p) => p.is_default)
  const working = !!s.turn
  return (
    <main
      class={`lock${working ? ' working' : ''}${s.prompt ? ' waiting' : ''}${s.link !== 'ready' ? ' away' : ''}`}
      onPointerDown={(e) => {
        e.preventDefault()
        onWake()
      }}
      aria-label="Lock screen. Touch or type to talk to Hermes"
    >
      <div class="lock-face">
        <div class="lock-time">{timeFmt.format(now)}</div>
        <div class="lock-date">
          <span>{dayFmt.format(now)}</span> <span>{dateFmt.format(now)}</span>
        </div>
        <div class="lock-who">
          {profile ? <Avatar profile={profile} size={26} /> : null}
          <span>{s.prompt ? `${profile?.display_name || 'Hermes'} needs you` : working ? `${profile?.display_name || 'Hermes'} is working` : `Touch or type to talk to ${profile?.display_name || 'Hermes'}`}</span>
        </div>
      </div>
      {s.widgets.length ? (
        <div class="lock-widgets">
          {s.widgets.map((w) => (
            <WidgetCard key={w.id} w={w} now={now} />
          ))}
        </div>
      ) : (
        <div class="lock-empty">
          <p>Ask Hermes to put things here: the weather, the time somewhere else, your inbox, anything.</p>
        </div>
      )}
    </main>
  )
}
