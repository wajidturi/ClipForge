import { useEffect, useMemo, useRef, useState, type PointerEvent } from 'react'
import { useTranslation } from 'react-i18next'

const STEP_S = 10 // one history point per 10 s (backend: SpikeDetector.history)
const H = 150
const PAD = { top: 10, right: 8, bottom: 20, left: 34 }

type Props = {
  /** messages per minute, oldest first, one per 10 s */
  history: number[]
  /** per point: the rate a spike needed (null while warming up) */
  threshold: (number | null)[]
  /** end time of the last point */
  end: string | null | undefined
  /** spike times (ISO) */
  spikes: string[]
}

function niceMax(v: number): number {
  const raw = Math.max(v, 1) * 1.15
  const mag = 10 ** Math.floor(Math.log10(raw))
  const n = raw / mag
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * mag
}

const clock = (ms: number) =>
  new Date(ms).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })

/** Chat messages per minute over the last minutes: the rate (area), the line it must
 * cross for a spike (dashed) and the spikes found (dots). */
export function ChatGraph({ history, threshold, end, spikes }: Props) {
  const { t } = useTranslation()
  const box = useRef<HTMLDivElement>(null)
  const [w, setW] = useState(600)
  const [hover, setHover] = useState<number | null>(null)

  useEffect(() => {
    const el = box.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(([e]) => setW(Math.max(200, Math.round(e.contentRect.width))))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  const n = history.length
  const endMs = end ? Date.parse(end) : 0
  const t0 = endMs - n * STEP_S * 1000
  const g = useMemo(() => {
    const max = niceMax(Math.max(...history, ...threshold.map((x) => x ?? 0)))
    const iw = w - PAD.left - PAD.right
    const ih = H - PAD.top - PAD.bottom
    const x = (i: number) => PAD.left + (n > 1 ? (i / (n - 1)) * iw : iw)
    const y = (v: number) => PAD.top + ih - (v / max) * ih
    const xAt = (ms: number) => PAD.left + ((ms - t0) / (endMs - t0)) * iw
    const line = history.map((v, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}`)
    const area = `${line.join(' ')} L${x(n - 1).toFixed(1)},${y(0)} L${x(0).toFixed(1)},${y(0)} Z`
    let dash = ''
    threshold.forEach((v, i) => {
      if (v == null) return
      const prev = i > 0 && threshold[i - 1] != null
      dash += `${prev ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)} `
    })
    return { max, x, y, xAt, line: line.join(' '), area, dash, iw }
  }, [history, threshold, w, n, t0, endMs])

  if (n < 2 || !end) return null
  const inRange = spikes
    .map((s) => Date.parse(s))
    .filter((ms) => ms >= t0 && ms <= endMs + STEP_S * 1000)

  const onMove = (e: PointerEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect()
    const px = ((e.clientX - r.left) / r.width) * w
    const i = Math.round(((px - PAD.left) / g.iw) * (n - 1))
    setHover(Math.min(n - 1, Math.max(0, i)))
  }
  const hv = hover != null ? { i: hover, rate: history[hover], line: threshold[hover] } : null
  const peak = Math.max(...history)
  const summary = t('live.graph.summary', {
    now: Math.round(history[n - 1]),
    peak: Math.round(peak),
    n: inRange.length,
  })

  return (
    <div
      className="mt-2 rounded-lg border border-border bg-surface-2/40 p-3"
      data-testid="chat-graph"
    >
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-muted">
        <span className="font-medium text-fg">{t('live.chat.graph')}</span>
        <span className="flex items-center gap-1.5">
          <span className="h-0.5 w-3 rounded bg-accent" aria-hidden />
          {t('live.graph.rate')}
        </span>
        <span className="flex items-center gap-1.5">
          <svg width="14" height="4" aria-hidden>
            <line
              x1="0"
              y1="2"
              x2="14"
              y2="2"
              stroke="var(--color-muted)"
              strokeWidth="1.5"
              strokeDasharray="3 2"
            />
          </svg>
          {t('live.graph.line')}
        </span>
        <span className="flex items-center gap-1.5">
          <span className="size-2 rounded-full bg-warn" aria-hidden />
          {t('live.graph.spike')}
        </span>
      </div>
      <div ref={box} className="relative mt-2">
        <svg
          width={w}
          height={H}
          viewBox={`0 0 ${w} ${H}`}
          role="img"
          aria-label={summary}
          className="block max-w-full touch-none"
          onPointerMove={onMove}
          onPointerLeave={() => setHover(null)}
        >
          {[0, 0.5, 1].map((f) => (
            <g key={f}>
              <line
                x1={PAD.left}
                x2={w - PAD.right}
                y1={g.y(g.max * f)}
                y2={g.y(g.max * f)}
                stroke="var(--color-border)"
                strokeWidth={1}
              />
              <text
                x={PAD.left - 6}
                y={g.y(g.max * f) + 3.5}
                textAnchor="end"
                fontSize="10"
                fill="var(--color-muted)"
                className="tabular-nums"
              >
                {Math.round(g.max * f)}
              </text>
            </g>
          ))}
          <path d={g.area} fill="var(--color-accent)" fillOpacity={0.14} />
          <path
            d={g.line}
            fill="none"
            stroke="var(--color-accent)"
            strokeWidth={2}
            strokeLinejoin="round"
            strokeLinecap="round"
          />
          {g.dash && (
            <path
              d={g.dash}
              fill="none"
              stroke="var(--color-muted)"
              strokeWidth={1.5}
              strokeDasharray="4 3"
            />
          )}
          {inRange.map((ms) => (
            <g key={ms}>
              <line
                x1={g.xAt(ms)}
                x2={g.xAt(ms)}
                y1={PAD.top}
                y2={H - PAD.bottom}
                stroke="var(--color-warn)"
                strokeWidth={1}
                strokeOpacity={0.5}
              />
              <circle
                cx={g.xAt(ms)}
                cy={PAD.top + 4}
                r={4.5}
                fill="var(--color-warn)"
                stroke="var(--color-surface)"
                strokeWidth={2}
              />
            </g>
          ))}
          {hv && (
            <g>
              <line
                x1={g.x(hv.i)}
                x2={g.x(hv.i)}
                y1={PAD.top}
                y2={H - PAD.bottom}
                stroke="var(--color-muted)"
                strokeWidth={1}
              />
              <circle
                cx={g.x(hv.i)}
                cy={g.y(hv.rate)}
                r={4}
                fill="var(--color-accent)"
                stroke="var(--color-surface)"
                strokeWidth={2}
              />
            </g>
          )}
          {[0, n - 1].map((i) => (
            <text
              key={i}
              x={g.x(i)}
              y={H - 5}
              textAnchor={i ? 'end' : 'start'}
              fontSize="10"
              fill="var(--color-muted)"
            >
              {clock(t0 + (i + 1) * STEP_S * 1000)}
            </text>
          ))}
        </svg>
        {hv && (
          <div
            role="status"
            className="pointer-events-none absolute top-0 z-10 rounded-md border border-border bg-surface px-2 py-1 text-[11px] shadow-sm"
            style={{
              left: Math.min(Math.max(g.x(hv.i) + 8, 0), w - 150),
            }}
          >
            <div className="text-muted tabular-nums">{clock(t0 + (hv.i + 1) * STEP_S * 1000)}</div>
            <div className="font-medium tabular-nums">
              {t('live.chat.rate', { rate: Math.round(hv.rate) })}
            </div>
            {hv.line != null && (
              <div className="text-muted">
                {t('live.graph.tipLine', { n: Math.round(hv.line) })}
              </div>
            )}
          </div>
        )}
      </div>
      <p className="sr-only">{summary}</p>
    </div>
  )
}
