import { useEffect, useRef, useState } from 'preact/hooks'
import { ago, domain, sourceLabel, when } from '../format'
import { Back, ChevronRight, Chats, Close, Compact, Compose, Copy, Edit, Expand, History, Keyboard, Lock, Reply, Search, Settings as SettingsIcon, Speaker } from '../icons'
import { plainText } from '../markdown'
import { REACTIONS } from '../press'
import { composerApi } from './Composer'
import { speech } from '../audio/speech'
import type { AppState } from '../protocol/state'
import type { Profile, Session, Settings } from '../protocol/types'
import { client, overlays, run, toast } from '../ui'
import { Avatar } from './Avatar'
import { Qr } from './Qr'
import { Sheet } from './Sheet'

function Head({ title, onBack }: { title: string; onBack?: () => void }) {
  return (
    <div class="sheet-head">
      {onBack ? (
        <button class="icon-btn" onClick={onBack} aria-label="Back">
          <Back />
        </button>
      ) : null}
      <h2>{title}</h2>
      <button class="icon-btn" onClick={() => overlays.close()} aria-label="Close">
        <Close />
      </button>
    </div>
  )
}

async function open(fields: Record<string, unknown>) {
  overlays.closeAll()
  await run('chat.open', fields)
}

export function ProfilesSheet({ s, initial }: { s: AppState; initial?: string }) {
  const [browsing, setBrowsing] = useState<string | null>(initial || null)
  const profile = s.profiles.find((p) => p.name === browsing)
  return (
    <Sheet tall label="Profiles and conversations">
      {profile ? (
        <SessionsView s={s} profile={profile} onBack={() => setBrowsing(null)} />
      ) : (
        <>
          <Head title="Profiles" />
          <div class="sheet-body">
            <div class="list">
              {s.profiles.map((p) => (
                <ProfileRow key={p.name} p={p} current={s.view?.profile === p.name} onBrowse={() => setBrowsing(p.name)} />
              ))}
            </div>
            {!s.profiles.length ? <div class="empty">No profiles yet.</div> : null}
          </div>
        </>
      )}
    </Sheet>
  )
}

function ProfileRow({ p, current, onBrowse }: { p: Profile; current: boolean; onBrowse: () => void }) {
  return (
    <div>
      <button class="list-item" onClick={() => void open({ profile: p.name })}>
        <Avatar profile={p} size={44} />
        <span class="list-text">
          <span class="list-title">
            <span>{p.display_name || p.name}</span>
            {current ? <span class="badge accent">Open</span> : null}
          </span>
          <span class="list-sub">{p.main?.preview || 'Start the main chat'}</span>
        </span>
        <span class="list-side">{p.main ? ago(p.main.last_active) : ''}</span>
      </button>
      <button class="subrow" onClick={onBrowse}>
        <span>Conversations</span>
        <ChevronRight size={18} />
      </button>
    </div>
  )
}

function SessionsView({ s, profile, onBack }: { s: AppState; profile: Profile; onBack: () => void }) {
  const [query, setQuery] = useState('')
  const [rows, setRows] = useState<Session[] | null>(null)
  const timer = useRef(0)

  useEffect(() => {
    window.clearTimeout(timer.current)
    let live = true
    timer.current = window.setTimeout(async () => {
      try {
        const r = await client().request<{ sessions: Session[] }>('sessions.list', { profile: profile.name, query: query || undefined, limit: 50 })
        if (live) setRows(r.sessions)
      } catch {
        if (live) setRows([])
      }
    }, query ? 250 : 0)
    return () => {
      live = false
    }
  }, [profile.name, query])

  return (
    <>
      <Head title={profile.display_name || profile.name} onBack={onBack} />
      <div class="sheet-body">
        <div class="search">
          <Search size={18} />
          <input class="field" type="search" placeholder="Search conversations" value={query} onInput={(e) => setQuery((e.target as HTMLInputElement).value)} aria-label="Search conversations" />
        </div>
        <button
          class="menu-item"
          onClick={async () => {
            overlays.closeAll()
            await run('chat.new', { profile: profile.name })
          }}
        >
          <Compose /> New chat
        </button>
        <div class="list">
          {(rows || []).map((r) => (
            <button key={r.id} class="list-item" onClick={() => void open({ profile: profile.name, session_id: r.is_main ? undefined : r.id })}>
              <span class="list-text">
                <span class="list-title">
                  <span>{r.is_main ? 'Main chat' : r.title || 'Untitled'}</span>
                  {s.view?.session_id === r.id ? <span class="badge accent">Open</span> : null}
                </span>
                <span class="list-sub">{r.preview}</span>
              </span>
              <span class="list-side">
                <span>{ago(r.last_active)}</span>
                {r.source && !r.is_main ? <span class="badge">{sourceLabel(r.source)}</span> : null}
              </span>
            </button>
          ))}
        </div>
        {rows && !rows.length ? <div class="empty">{query ? 'Nothing matches that.' : 'No conversations yet.'}</div> : null}
        {!rows ? <div class="empty">Loading</div> : null}
      </div>
    </>
  )
}

/** The main chats of the open profile: the one it has now, then earlier ones a quiet spell (or New
 * chat) set aside. How a desk without side chats goes back to an earlier conversation. */
export function EarlierSheet({ s }: { s: AppState }) {
  const profile = s.view?.profile || s.settings.default_profile || 'default'
  const [rows, setRows] = useState<Session[] | null>(null)

  useEffect(() => {
    let live = true
    client()
      .request<{ sessions: Session[] }>('sessions.list', { profile, main: true, limit: 30 })
      .then((r) => live && setRows(r.sessions), () => live && setRows([]))
    return () => {
      live = false
    }
  }, [profile])

  return (
    <Sheet tall label="Earlier chats">
      <Head title="Earlier chats" />
      <div class="sheet-body">
        <button
          class="menu-item"
          disabled={s.link !== 'ready' || !!s.view?.fresh}
          onClick={async () => {
            overlays.closeAll()
            await run('chat.new', { main: true })
          }}
        >
          <Compose /> New chat
        </button>
        <div class="list">
          {(rows || []).map((r) => (
            <button key={r.id} class="list-item" onClick={() => void open({ profile, session_id: r.is_main ? undefined : r.id })}>
              <span class="list-text">
                <span class="list-title">
                  <span>{when(r.last_active) || 'Not used yet'}</span>
                  {s.view?.session_id === r.id ? <span class="badge accent">Open</span> : null}
                </span>
                <span class="list-sub">{r.preview || 'Nothing said yet'}</span>
              </span>
            </button>
          ))}
        </div>
        {rows && !rows.length ? <div class="empty">No earlier chats yet.</div> : null}
        {!rows ? <div class="empty">Loading</div> : null}
      </div>
    </Sheet>
  )
}

export function MenuSheet({ s }: { s: AppState }) {
  const ready = s.link === 'ready'
  const full = s.settings.conversations
  return (
    <Sheet label="Menu">
      <div class="sheet-body">
        {!full ? (
          <>
            <button class="menu-item" disabled={!ready || !!s.view?.fresh} onClick={async () => {
              overlays.closeAll()
              await run('chat.new', { main: true })
            }}>
              <Compose /> New chat
            </button>
            <button class="menu-item" onClick={() => overlays.open({ kind: 'earlier' })}>
              <History /> Earlier chats
            </button>
          </>
        ) : null}
        {full ? (
          <>
            <button class="menu-item" disabled={!ready} onClick={async () => {
              overlays.closeAll()
              await run('chat.new', {})
            }}>
              <Compose /> New chat
            </button>
            {s.features.compact ? (
            <button class="menu-item" disabled={!ready || !s.view?.messages.length} onClick={async () => {
              overlays.closeAll()
              await run('chat.compact')
            }}>
              <Compact />
              <span>
                Compact this chat
                <small>Summarise older messages so Hermes starts fresh, keeping the gist.</small>
              </span>
            </button>
            ) : null}
            <button class="menu-item" onClick={() => overlays.open({ kind: 'profiles', profile: s.view?.profile })}>
              <Chats /> Conversations
            </button>
          </>
        ) : null}
        {s.features.speech ? (
        <button
          class="menu-item"
          role="switch"
          aria-checked={s.settings.read_aloud}
          onClick={() => void run('settings.set', { changes: { read_aloud: !s.settings.read_aloud } })}
        >
          <Speaker />
          <span>
            Read replies aloud
            <small>{s.settings.read_aloud ? 'On: each reply is spoken as it is written.' : 'Off: tap the speaker on a reply to hear it.'}</small>
          </span>
          <span class={`switch${s.settings.read_aloud ? ' on' : ''}`} aria-hidden="true" />
        </button>
        ) : null}
        <button class="menu-item" onClick={() => overlays.open({ kind: 'settings' })}>
          <SettingsIcon /> Settings
        </button>
        <button class="menu-item" onClick={() => {
          overlays.closeAll()
          window.dispatchEvent(new Event('lantern:lock'))
        }}>
          <Lock /> Lock screen
        </button>
        <button class="menu-item" onClick={() => overlays.open({ kind: 'shortcuts' })}>
          <Keyboard /> Keyboard shortcuts
        </button>
      </div>
    </Sheet>
  )
}

/** One key combination, drawn as keys: `combo('Ctrl', ',')`. */
function combo(...keys: string[]) {
  return (
    <span class="combo">
      {keys.map((k, i) => (
        <span key={k}>
          {i ? '+' : ''}
          <kbd>{k}</kbd>
        </span>
      ))}
    </span>
  )
}

type KeyRow = { keys: preact.ComponentChildren; what: string; full?: boolean }

const KEYS: KeyRow[] = [
  { keys: 'Type anywhere', what: 'Write to Hermes' },
  { keys: combo('Enter'), what: 'Send' },
  { keys: combo('Shift', 'Enter'), what: 'New line' },
  { keys: combo('Ctrl', 'Enter'), what: 'Send for a full answer' },
  { keys: 'Right-click, or hold', what: "A message's menu: react, reply, longer answer" },
  { keys: <>{combo('↑')} in an empty box</>, what: 'Bring back your last message' },
  { keys: combo('/'), what: 'Hermes commands' },
  { keys: combo('Esc'), what: 'Stop Hermes, or close this' },
  { keys: <>{combo('Page Up')} {combo('Page Down')}</>, what: 'Scroll the conversation' },
  { keys: <>{combo('Ctrl', '↑')} {combo('Ctrl', '↓')}</>, what: 'Previous or next message' },
  { keys: combo('Ctrl', 'End'), what: 'Jump to the latest' },
  { keys: combo('Tab'), what: 'Move between buttons' },
  { keys: combo('Ctrl', 'N'), what: 'New chat' },
  { keys: combo('Ctrl', 'O'), what: 'Earlier chats' },
  { keys: combo('Ctrl', 'K'), what: 'Profiles and conversations', full: true },
  { keys: combo('Ctrl', ','), what: 'Settings' },
  { keys: combo('?'), what: 'This list' },
]

export function ShortcutsSheet({ s }: { s: AppState }) {
  return (
    <Sheet tall label="Keyboard shortcuts">
      <Head title="Keyboard shortcuts" />
      <div class="sheet-body">
        <dl class="keys">
          {KEYS.filter((r) => !r.full || s.settings.conversations).map((r) => (
            <div key={r.what} class="key-row">
              <dt>{r.keys}</dt>
              <dd>{r.what}</dd>
            </div>
          ))}
        </dl>
      </div>
    </Sheet>
  )
}

/** One line on how the desk stands with Hermes as one of its MCP servers. */
function mcpLine(s: AppState): string {
  const m = s.mcp
  if (!s.settings.hermes_tools) return 'Off: Hermes cannot change this desk.'
  if (!m || m.state === 'off') return 'Starting.'
  if (m.state === 'registering') return 'Telling Hermes about this desk.'
  if (m.state === 'connected') return `Hermes can reach this desk${m.calls ? ` and has used it ${m.calls} ${m.calls === 1 ? 'time' : 'times'}` : ''}. Ask it for widgets or a new look.`
  return m.error || 'Hermes cannot reach this desk.'
}

function Segmented<K extends string>({ value, options, onPick }: { value: K; options: [K, string][]; onPick: (k: K) => void }) {
  return (
    <div class="segmented" role="group">
      {options.map(([k, label]) => (
        <button key={k} aria-pressed={value === k} onClick={() => onPick(k)}>
          {label}
        </button>
      ))}
    </div>
  )
}

export function SettingsSheet({ s }: { s: AppState }) {
  const set = (changes: Partial<Settings>) => void run('settings.set', { changes })
  return (
    <Sheet tall label="Settings">
      <Head title="Settings" />
      <div class="sheet-body">
        <div class="group">
          <h3>Text size</h3>
          <Segmented value={s.settings.text_size} options={[['compact', 'Compact'], ['comfortable', 'Comfortable'], ['large', 'Large']]} onPick={(text_size) => set({ text_size })} />
        </div>
        <div class="group">
          <h3>Theme</h3>
          <Segmented value={s.settings.theme} options={[['dark', 'Dark'], ['light', 'Light'], ['auto', 'Auto']]} onPick={(theme) => set({ theme })} />
          <p class="note">Auto is light from 07:00 to 19:00 and dark the rest of the time.</p>
        </div>
        <div class="group">
          <h3>Conversations</h3>
          <button
            class="menu-item panel-switch"
            role="switch"
            aria-checked={s.settings.conversations}
            onClick={() => void set({ conversations: !s.settings.conversations })}
          >
            <Chats />
            <span>
              Profiles and side chats
              <small>
                {s.settings.conversations
                  ? 'On: New chat, side chats, compaction and every profile are on the screen.'
                  : 'Off: the desk is one conversation with Hermes, the same main chat as your phone and computer.'}
              </small>
            </span>
            <span class={`switch${s.settings.conversations ? ' on' : ''}`} aria-hidden="true" />
          </button>
        </div>
        <div class="group">
          <h3>Replies</h3>
          <button
            class="menu-item panel-switch"
            role="switch"
            aria-checked={s.settings.short_replies}
            onClick={() => void set({ short_replies: !s.settings.short_replies })}
          >
            <Expand />
            <span>
              Short replies on the desk
              <small>
                {s.settings.short_replies
                  ? 'On: messages typed here ask for a short, complete answer. Hold Send for a full one. Your phone and computer are not affected.'
                  : 'Off: Hermes answers at its usual length.'}
              </small>
            </span>
            <span class={`switch${s.settings.short_replies ? ' on' : ''}`} aria-hidden="true" />
          </button>
          {s.hermes.reactions_seen === false ? (
            <>
              <p class="note">Your reactions are kept in Hermes, but it only passes them to the agent with reactions turned on.</p>
              <div class="row" style={{ marginTop: '8px' }}>
                <button class="btn" onClick={() => void run('reactions.enable')}>
                  Turn on reactions in Hermes
                </button>
              </div>
            </>
          ) : s.hermes.reactions_seen ? (
            <p class="note">Hermes passes your reactions to the agent.</p>
          ) : null}
        </div>
        <div class="group">
          <h3>Lock screen</h3>
          <Segmented
            value={String(s.settings.lock_after_s) as '60' | '120' | '300' | '0'}
            options={[['60', '1 min'], ['120', '2 min'], ['300', '5 min'], ['0', 'Never']]}
            onPick={(v) => set({ lock_after_s: Number(v) })}
          />
          <p class="note">The clock and widgets show after this long without use. Touch or type to come back.</p>
        </div>
        <div class="group">
          <h3>Hermes on this desk</h3>
          <button
            class="menu-item panel-switch"
            role="switch"
            aria-checked={s.settings.hermes_tools}
            onClick={() => void set({ hermes_tools: !s.settings.hermes_tools })}
          >
            <Chats />
            <span>
              Let Hermes add widgets and change the look
              <small>{mcpLine(s)}</small>
            </span>
            <span class={`switch${s.settings.hermes_tools ? ' on' : ''}`} aria-hidden="true" />
          </button>
          {s.settings.hermes_tools && s.mcp && (s.mcp.state === 'unreachable' || s.mcp.state === 'error') ? (
            <div class="row" style={{ marginTop: '8px' }}>
              <button class="btn" onClick={() => void run('mcp.retry')}>
                Try again
              </button>
            </div>
          ) : null}
          <div class="row" style={{ marginTop: '8px' }}>
            <button class="btn" disabled={!s.widgets.length} onClick={() => void run('widgets.clear')}>
              Clear widgets
            </button>
            <button class="btn" disabled={!Object.keys(s.theme || {}).length || s.theme?.from === 'settings'} onClick={() => void run('theme.reset')}>
              Reset colours
            </button>
          </div>
        </div>
        <div class="group">
          <h3>Hermes</h3>
          <div class="panel">
            <div class="kv">
              <span>Address</span>
              <span>{s.server ? domain(s.server.url) : 'Not set'}</span>
            </div>
            <div class="kv">
              <span>Signed in as</span>
              <span>{s.account?.username || 'Nobody'}</span>
            </div>
            <div class="kv">
              <span>Hermes version</span>
              <span>{s.server?.version || 'Unknown'}</span>
            </div>
          </div>
          {s.account ? (
            <div class="row" style={{ marginTop: '10px' }}>
              <button
                class="btn danger"
                onClick={async () => {
                  if (!window.confirm('Sign out of Hermes on this device? The saved password is erased too.')) return
                  overlays.closeAll()
                  await run('signout')
                }}
              >
                Sign out
              </button>
            </div>
          ) : null}
        </div>
        <div class="group">
          <h3>About</h3>
          <div class="panel">
            <div class="kv">
              <span>Device</span>
              <span>{s.device?.name || 'This device'}</span>
            </div>
            <div class="kv">
              <span>Software</span>
              <span>Lantern</span>
            </div>
          </div>
          <p class="note">Sound, screen sleep, Wi-Fi and Bluetooth settings arrive in a later update.</p>
        </div>
      </div>
    </Sheet>
  )
}

export function QrSheet({ url, title, hint }: { url: string; title?: string; hint?: string }) {
  return (
    <Sheet center label="Open on your phone">
      <Head title="Open on your phone" />
      <div class="sheet-body">
        <div class="qr">
          <Qr text={url} />
          <div class="qr-text">
            {title ? <div class="qr-title">{title}</div> : null}
            <div class="qr-url">{url}</div>
            <div class="qr-hint">{hint || 'Point your phone’s camera at the code to open the link.'}</div>
          </div>
        </div>
      </div>
    </Sheet>
  )
}

/** Hold or right-click a message: react, reply, ask for more, and the like. */
export function MessageMenu({ s, id }: { s: AppState; id: string }) {
  const m = s.view?.messages.find((x) => x.id === id)
  if (!m) return null
  const mine = m.role === 'user'
  const ready = s.link === 'ready'
  const excerpt = plainText(m.text.replace(/^(> .*\n)+/, ''))
  const short = excerpt.length > 90 ? excerpt.slice(0, 88).trimEnd() + '…' : excerpt
  const reacted = new Set((m.reactions || []).filter((r) => r.author === 'you').map((r) => r.emoji))
  const done = () => overlays.closeAll()
  return (
    <Sheet center label={mine ? 'Your message' : 'Reply from Hermes'}>
      <div class="sheet-body msg-menu">
        <p class="msg-menu-quote">{short || 'A picture or file'}</p>
        <div class="reaction-row" role="group" aria-label="React">
          {REACTIONS.map((e) => (
            <button
              key={e}
              class={reacted.has(e) ? 'on' : ''}
              aria-pressed={reacted.has(e)}
              aria-label={`React ${e}`}
              disabled={!ready}
              onClick={() => {
                done()
                void run('react', { message_id: m.id, emoji: e })
              }}
            >
              {e}
            </button>
          ))}
        </div>
        {!mine && !m.command ? (
          <button class="menu-item" disabled={!ready || !!s.turn} onClick={() => {
            done()
            void run('expand', { message_id: m.id })
          }}>
            <Expand />
            <span>
              Longer answer
              <small>Ask Hermes for the full version of this</small>
            </span>
          </button>
        ) : null}
        <button class="menu-item" onClick={() => {
          done()
          composerApi.setReply({ id: m.id, excerpt: excerpt.slice(0, 120) })
        }}>
          <Reply /> Reply
        </button>
        {mine ? (
          <button class="menu-item" onClick={() => {
            done()
            composerApi.setText(m.text.replace(/^(> .*\n)+\n?/, ''))
          }}>
            <Edit /> Edit and send again
          </button>
        ) : null}
        {!mine && s.features.speech ? (
          <button class="menu-item" onClick={() => {
            done()
            speech.prime()
            void run('speak', { message_id: m.id })
          }}>
            <Speaker /> Read aloud
          </button>
        ) : null}
        <button class="menu-item" onClick={async () => {
          done()
          try {
            await navigator.clipboard.writeText(m.text)
            toast('Copied.', 'info')
          } catch {
            toast('The desk could not copy that.')
          }
        }}>
          <Copy /> Copy text
        </button>
        {s.hermes.reactions_seen === false ? (
          <p class="note">Hermes keeps your reactions, but only passes them to the agent with reactions turned on. You can turn that on in Settings.</p>
        ) : null}
      </div>
    </Sheet>
  )
}

