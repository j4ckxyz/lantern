// Lock-screen widgets, one fixed drawing per type. Hermes only ever supplies data (see
// src/lantern/widgets.py), so nothing it sends can lay itself out or run.
import { TrendDown, TrendFlat, TrendUp } from '../icons'
import type { Widget } from '../protocol/types'

const timeIn = (zone: string, now: Date) => {
  try {
    return new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit', timeZone: zone }).format(now)
  } catch {
    return '--:--'
  }
}

/** "Tomorrow", "Yesterday" or "", and the difference from here, for a clock in another zone. */
function clockNote(zone: string, now: Date): string {
  try {
    const day = (tz?: string) => new Intl.DateTimeFormat('en-GB', { timeZone: tz, year: 'numeric', month: '2-digit', day: '2-digit' }).format(now)
    const there = day(zone)
    const here = day()
    const minutes = (tz?: string) => {
      const parts = new Intl.DateTimeFormat('en-GB', { timeZone: tz, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).formatToParts(now)
      const get = (t: string) => Number(parts.find((p) => p.type === t)?.value || 0)
      return get('hour') * 60 + get('minute')
    }
    let diff = minutes(zone) - minutes()
    const dayWord = there === here ? '' : there > here ? 'Tomorrow' : 'Yesterday'
    if (dayWord === 'Tomorrow') diff += 24 * 60
    if (dayWord === 'Yesterday') diff -= 24 * 60
    const hours = diff / 60
    const offset = diff === 0 ? 'Same time' : `${hours > 0 ? '+' : ''}${Number.isInteger(hours) ? hours : hours.toFixed(1)} h`
    return dayWord ? `${dayWord}, ${offset}` : offset
  } catch {
    return ''
  }
}

const num = (v: number | undefined, digits = 0) => (typeof v === 'number' ? v.toFixed(digits) : '')

/** A widget image: a tiny grid of palette colours, drawn as SVG cells. Nothing is fetched. */
function WidgetArt({ cols, rows, colours, cells }: { cols?: number; rows?: number; colours?: string[]; cells?: string }) {
  const valid = typeof cols === 'number' && typeof rows === 'number' && cols > 0 && rows > 0 && cols * rows <= 1024 &&
    Array.isArray(colours) && colours.length >= 1 && colours.length <= 16 && colours.every((c) => HEX.test(c)) &&
    typeof cells === 'string' && cells.length === cols * rows && /^[0-9a-f]+$/.test(cells) &&
    [...cells].every((ch) => parseInt(ch, 16) < colours.length)
  if (!valid || !cells || !colours || cols === undefined || rows === undefined) return null
  const rects = []
  for (let r = 0; r < rows; r++) {
    let col = 0
    while (col < cols) {
      const ch = cells[r * cols + col]
      let end = col + 1
      while (end < cols && cells[r * cols + end] === ch) end++
      rects.push(<rect key={`${r}-${col}`} x={col} y={r} width={end - col} height={1} fill={colours[parseInt(ch, 16)]} />)
      col = end
    }
  }
  return (
    <svg class="w-art" viewBox={`0 0 ${cols} ${rows}`} role="img" aria-label="Picture" shape-rendering="crispEdges">
      {rects}
    </svg>
  )
}

const HEX = /^#[0-9a-f]{6}$/i

/** A widget's own colours as CSS variables. The service checked them; they go into a style, so
 *  anything that is not a plain colour is dropped here too. */
function styleOf(w: Widget): { vars: Record<string, string>; classes: string } {
  const vars: Record<string, string> = {}
  let classes = ''
  if (w.style?.accent && HEX.test(w.style.accent)) {
    vars['--w-accent'] = w.style.accent
    classes += ' has-accent'
  }
  if (w.style?.background && HEX.test(w.style.background)) {
    vars['--w-bg'] = w.style.background
    classes += ' has-bg'
  }
  return { vars, classes }
}

export function WidgetCard({ w, now }: { w: Widget; now: Date }) {
  const d = w.data || {}
  const status = w.error ? 'Could not update' : w.stale ? 'Out of date' : ''
  const { vars, classes } = styleOf(w)
  return (
    <section
      class={`widget ${w.type} ${w.size}${w.error || w.stale ? ' dim' : ''}${classes}`}
      style={vars}
      aria-label={w.title || w.type}
    >
      {w.title ? <h3 class="w-title">{w.title}</h3> : null}
      {w.type === 'clock' && w.zone ? (
        <>
          <div class="w-big">{timeIn(w.zone, now)}</div>
          <div class="w-cap">{clockNote(w.zone, now)}</div>
        </>
      ) : null}
      {w.type === 'weather' ? (
        d.temperature !== undefined ? (
          <>
            <div class="w-big">
              {num(d.temperature)}
              <span class="w-unit">°{w.units || 'C'}</span>
            </div>
            <div class="w-cap">
              {d.summary}
              {d.high !== undefined && d.low !== undefined ? ` · ${num(d.high)}° / ${num(d.low)}°` : ''}
            </div>
          </>
        ) : (
          <div class="w-cap">{w.error ? '' : 'Fetching the weather'}</div>
        )
      ) : null}
      {w.type === 'stat' ? (
        <>
          <div class="w-big">
            {d.value !== undefined ? (typeof d.value === 'number' ? d.value.toLocaleString('en-GB') : d.value) : '–'}
            {d.unit ? <span class="w-unit">{d.unit}</span> : null}
            {d.trend ? (
              <span class={`w-trend ${d.trend}`} role="img" aria-label={d.trend === 'up' ? 'Rising' : d.trend === 'down' ? 'Falling' : 'Steady'}>
                {d.trend === 'up' ? <TrendUp size={18} /> : d.trend === 'down' ? <TrendDown size={18} /> : <TrendFlat size={18} />}
              </span>
            ) : null}
          </div>
          {d.caption ? <div class="w-cap">{d.caption}</div> : null}
        </>
      ) : null}
      {w.type === 'text' ? <p class="w-text">{d.text}</p> : null}
      {w.type === 'list' ? (
        <ul class="w-list">
          {(d.items || []).map((item, i) => (
            <li key={i}>
              <span class="w-item">{item.text}</span>
              {item.detail ? <span class="w-detail">{item.detail}</span> : null}
            </li>
          ))}
          {!(d.items || []).length ? <li class="w-empty">Nothing here</li> : null}
        </ul>
      ) : null}
      {w.type === 'progress' ? (
        <>
          <div class="w-bar" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round((Number(d.value) || 0) * 100)}>
            <i style={{ width: `${Math.round((Number(d.value) || 0) * 100)}%` }} />
          </div>
          {d.caption ? <div class="w-cap">{d.caption}</div> : null}
        </>
      ) : null}
      {w.type === 'image' ? (
        <>
          <WidgetArt cols={d.cols} rows={d.rows} colours={d.colours} cells={d.cells} />
          {d.caption ? <div class="w-cap">{d.caption}</div> : null}
        </>
      ) : null}
      {w.type === 'system' ? (
        <>
          <div class="w-sys">
            <span>CPU {num(d.cpu)}%</span>
            <span>RAM {num(d.memory)}%</span>
            <span>Disk {num(d.storage)}%</span>
          </div>
          {d.memory_used_mb !== undefined && d.memory_total_mb !== undefined ? (
            <div class="w-cap">
              {`${(d.memory_used_mb / 1024).toFixed(1)} / ${(d.memory_total_mb / 1024).toFixed(1)} GB RAM`}
            </div>
          ) : null}
        </>
      ) : null}
      {status ? <div class="w-status">{status}</div> : null}
    </section>
  )
}
