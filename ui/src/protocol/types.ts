// The shapes in docs/local-api.md, one to one.

export type LinkState = 'setup' | 'signin' | 'connecting' | 'offline' | 'ready'

export interface MainChat {
  id: string
  preview: string
  last_active: number
  message_count: number
}

export interface Profile {
  name: string
  display_name: string
  is_default: boolean
  avatar: string | null
  main: MainChat | null
}

export interface Media {
  id: string
  kind: 'image' | 'audio' | 'file'
  name: string
  mime: string
  size?: number
  url: string
  /** A phone-reachable address for the same file (the Hermes dashboard's download link), for the QR code. */
  link?: string
}

export interface Message {
  id: string
  role: 'user' | 'assistant'
  text: string
  ts: number
  media: Media[]
  interim?: boolean
  voice?: boolean
  error?: string
  /** Set on the output of a slash command: the command that produced it. */
  command?: string
  reactions?: Reaction[]
}

export interface Reaction {
  emoji: string
  author: 'you' | 'hermes'
}

/** A slash command Hermes offers (from `commands.list`). */
export interface Command {
  name: string
  description: string
  args: 'text' | 'options' | 'mixed' | null
  options?: string[]
}

export interface View {
  profile: string
  session_id: string
  kind: 'main' | 'session'
  title: string
  messages: Message[]
  has_more: boolean
  /** A new main chat after a quiet spell (or New chat): made in Hermes by the first message. */
  fresh?: boolean
  /** The chat that was open before a fresh one, to go back to. */
  earlier?: Earlier
}

export interface Earlier {
  session_id: string
  kind: 'main' | 'session'
  title: string
  preview: string
  last_active: number | null
}

export interface Tool {
  id: string
  name: string
  label: string
  state: 'running' | 'done' | 'failed'
  progress?: number
  duration_s?: number
}

export interface Turn {
  id: string
  started: number
  text: string
  status: string
  tools: Tool[]
}

export interface Choice {
  id: string
  label: string
}

export interface Prompt {
  id: string
  kind: 'approval' | 'clarify'
  title: string
  text: string
  command?: string
  choices: Choice[]
  free_text: boolean
}

export interface Session {
  id: string
  title: string
  preview: string
  source: string
  last_active: number
  message_count: number
  is_main: boolean
}

export interface LinkPreview {
  url: string
  title: string | null
  description: string | null
  site: string | null
  favicon: string | null
  image: string | null
}

export interface Settings {
  text_size: 'compact' | 'comfortable' | 'large'
  theme: 'dark' | 'light' | 'auto'
  sounds: boolean
  sound_volume: number
  speech_volume: number
  speech_speed: number
  read_aloud: boolean
  brightness: number
  now_playing: boolean
  dim_after_s: number
  off_after_s: number
  quiet_start: string
  quiet_end: string
  /** Off for the whole of quiet hours (the native screen reads it; this screen keeps quiet hours as before). */
  off_during_quiet: boolean
  touch_keyboard: 'auto' | 'always'
  default_profile: string
  /** Seconds of quiet before the desk shows a fresh chat; 0 never. */
  new_chat_after_s: number
  conversations: boolean
  /** The small display's highlight colour when the look has none: a name, or "#rrggbb". This screen
   *  takes its colours from the theme. */
  accent: 'amber' | 'green' | 'blue' | 'white' | string
  /** A typeface installed on the desk, by its family name; "" for Lantern's own. */
  font: string
  /** The small display's microphone (an ALSA device), "" for the first USB one. */
  mic: string
  /** The small display's touch panel calibration, saved by `lantern display --calibrate`. */
  touch_calibration: number[] | null
  hermes_tools: boolean
  lock_after_s: number
  short_replies: boolean
}

/** A lock-screen widget, as Hermes defined it (values already fetched where it fetches its own). */
export interface Widget {
  id: string
  type: 'clock' | 'weather' | 'stat' | 'text' | 'list' | 'progress' | 'image' | 'system'
  title: string
  size: 'small' | 'wide'
  zone?: string
  units?: 'C' | 'F'
  data: {
    value?: number | string
    unit?: string
    caption?: string
    trend?: 'up' | 'down' | 'flat'
    text?: string
    items?: { text: string; detail?: string }[]
    temperature?: number
    summary?: string
    high?: number
    low?: number
    wind?: number
    cols?: number
    rows?: number
    colours?: string[]
    cells?: string
    cpu?: number
    memory?: number
    storage?: number
    memory_used_mb?: number
    memory_total_mb?: number
    storage_used_gb?: number
    storage_total_gb?: number
  }
  updated?: number
  from?: string
  error?: string
  stale?: boolean
  /** Its own colours (the look's for its type or id, then Hermes's for it), checked by the service:
   *  accent for its title and big number, background for its card in the dark theme. */
  style?: { accent?: string; background?: string }
}

export interface Theme {
  /** Who chose these colours: the look in settings.toml, or Hermes (a reset puts the look back). */
  from?: 'settings' | 'hermes'
  preset?: string
  accent?: string
  on_accent?: string
  background?: string
  aura?: { idle?: string; working?: string; waiting?: string }
  /** Colours for widgets by id or type. The service applies them to each widget's style. */
  widgets?: Record<string, { accent?: string; background?: string }>
}

export interface McpStatus {
  state: 'off' | 'registering' | 'connected' | 'unreachable' | 'error'
  url: string
  error: string
  calls: number
  tools?: number
}

export const DEFAULT_SETTINGS: Settings = {
  text_size: 'comfortable',
  theme: 'dark',
  sounds: false,
  sound_volume: 0.4,
  speech_volume: 0.8,
  speech_speed: 1,
  read_aloud: false,
  brightness: 0.8,
  now_playing: true,
  dim_after_s: 120,
  off_after_s: 600,
  quiet_start: '23:00',
  quiet_end: '07:00',
  off_during_quiet: false,
  touch_keyboard: 'auto',
  default_profile: 'default',
  new_chat_after_s: 14400,
  conversations: false,
  accent: 'amber',
  font: '',
  mic: '',
  touch_calibration: null,
  hermes_tools: true,
  lock_after_s: 120,
  short_replies: true,
}

export interface Hello {
  type: 'hello'
  version: number
  state: LinkState
  error: string
  detail: string
  server: { url: string; version: string } | null
  device: { name: string } | null
  account: { username: string; remembered: boolean } | null
  profiles: Profile[]
  view: View | null
  turn: Turn | null
  prompt: Prompt | null
  settings: Partial<Settings>
  dev: boolean
  pairing?: Pairing | null
  /** Whether the service can take voice messages (it has an OpenRouter key), and if not, why. */
  voice?: { available: boolean; error: string }
  features?: Partial<Features>
  widgets?: Widget[]
  theme?: Theme
  mcp?: McpStatus
  hermes?: HermesSettings
}

/** Settings of Hermes's own that matter to the desk. */
export interface HermesSettings {
  /** Whether Hermes tells the model about reactions (its display.message_reactions); null when unknown. */
  reactions_seen: boolean | null
}

/** A voice message's progress, from whichever screen recorded it (`voice.*` operations). */
export type VoiceState = 'listening' | 'transcribing' | 'transcript' | 'cancelled' | 'error'

/** What the connected Hermes can do for the desk; an older Hermes may lack some of it. */
export interface Features {
  commands: boolean
  compact: boolean
  profiles: boolean
  speech: boolean
}

export const ALL_FEATURES: Features = { commands: true, compact: true, profiles: true, speech: true }

/** Setting the desk up from a phone: a one-time page on the local network (`pair.start`). */
export interface Pairing {
  state: 'waiting' | 'working' | 'done' | 'failed' | 'stopped'
  error: string
  code: string
  expires_in: number
  url: string
  addresses: string[]
}

export type ServerEvent =
  | Hello
  | { type: 'link'; state: LinkState; error?: string; detail?: string; retry_in?: number }
  | { type: 'profiles'; profiles: Profile[] }
  | { type: 'view'; view: View }
  | { type: 'title'; session_id: string; title: string }
  | { type: 'message'; message: Message }
  | { type: 'turn.start'; turn: Turn }
  | { type: 'turn.delta'; text: string }
  | { type: 'turn.activity'; status: string; tools: Tool[] }
  | { type: 'turn.end'; outcome: 'success' | 'failure' | 'cancelled'; error?: string }
  | { type: 'prompt'; prompt: Prompt }
  | { type: 'prompt.close'; id: string }
  | { type: 'attention'; profile: string; session_id: string; preview: string }
  | { type: 'notice'; text: string; level: 'info' | 'warning' | 'error'; ttl_s: number }
  | { type: 'settings'; settings: Partial<Settings> }
  | { type: 'lock'; off?: boolean }
  | { type: 'speech.start'; id: string; message_id: string; sample_rate: number }
  | { type: 'speech.end'; id: string; reason: 'done' | 'stopped' | 'error'; error?: string }
  | { type: 'speech.clip'; id: string; message_id: string; url: string }
  | { type: 'pair'; pairing: Pairing }
  | { type: 'voice'; id: string; state: VoiceState; text?: string; message_id?: string; error?: string }
  | { type: 'features'; features: Partial<Features> }
  | { type: 'widgets'; widgets: Widget[] }
  | { type: 'theme'; theme: Theme }
  | { type: 'mcp'; mcp: McpStatus }
  | { type: 'hermes'; hermes: HermesSettings }
  | { type: 'result'; req: string | null; ok: boolean; error?: string; [key: string]: unknown }
