import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { AlertCircle, Hand, LineChart, RefreshCw } from 'lucide-react'
import { tempoStyle } from './tempo'
import { VACATION_COLOR, fmtDegrees } from './vacation'

const RANGES = [
  { key: '6h', label: '6 h' },
  { key: '24h', label: '24 h' },
  { key: '48h', label: '2 j' },
  { key: '7d', label: '7 j' },
  { key: '30d', label: '30 j' },
]

// X graduations per range, in hours : [desktop, mobile].
const TICK_HOURS = { '6h': [1, 2], '24h': [3, 6], '48h': [6, 12], '7d': [24, 48], '30d': [120, 240] }

const REFRESH_MS = 60000

// Colour-blind safe palette. A colour follows the room, never its rank.
const ROOM_COLORS = {
  Salon: '#257de0',
  'Chambre Charlie': '#e24d8b',
  'Chambre Victor': '#008a17',
  'Chambre Parents': '#f2a600',
}
const SPARE_COLORS = ['#7c3aed', '#0891b2', '#b45309', '#475569']
const roomColor = (name) => {
  if (ROOM_COLORS[name]) return ROOM_COLORS[name]
  const hash = [...name].reduce((h, c) => (h * 31 + c.charCodeAt(0)) >>> 0, 7)
  return SPARE_COLORS[hash % SPARE_COLORS.length]
}

const COLORS = {
  avg: '#0f172a',
  setpoint: '#64748b',
  heatBand: '#fb923c',
  heatBar: '#ea580c',
  vacation: VACATION_COLOR,
  grid: '#e2e8f0',
  axis: '#64748b',
}

const fmtTemp = (v) => (v == null ? '—' : v.toLocaleString('fr-FR', { minimumFractionDigits: 1, maximumFractionDigits: 1 }))
const fmtHour = (d) => d.toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' })
const fmtDay = (d) => d.toLocaleDateString('fr-FR', { weekday: 'short', day: 'numeric' })

const dayLabel = (d) => {
  const today = new Date()
  const yesterday = new Date(today)
  yesterday.setDate(today.getDate() - 1)
  if (d.toDateString() === today.toDateString()) return "Aujourd'hui"
  if (d.toDateString() === yesterday.toDateString()) return 'Hier'
  return d.toLocaleDateString('fr-FR', { weekday: 'short', day: 'numeric', month: 'short' })
}

const useIsNarrow = () => {
  const query = '(max-width: 767px)'
  const [narrow, setNarrow] = useState(() => window.matchMedia(query).matches)
  useEffect(() => {
    const mql = window.matchMedia(query)
    const onChange = (e) => setNarrow(e.matches)
    mql.addEventListener('change', onChange)
    return () => mql.removeEventListener('change', onChange)
  }, [])
  return narrow
}

const useWidth = () => {
  const ref = useRef(null)
  const [width, setWidth] = useState(0)
  // Measured synchronously first : ResizeObserver may not deliver before the
  // page is painted (background tab), which left the chart empty.
  useLayoutEffect(() => {
    if (!ref.current) return undefined
    setWidth(Math.floor(ref.current.getBoundingClientRect().width))
    const observer = new ResizeObserver((entries) => setWidth(Math.floor(entries[0].contentRect.width)))
    observer.observe(ref.current)
    return () => observer.disconnect()
  }, [])
  return [ref, width]
}

// Ticks on local wall-clock multiples of `hours` (midnight for whole days).
const timeTicks = (startMs, endMs, hours) => {
  const ticks = []
  const d = new Date(startMs)
  d.setMinutes(0, 0, 0)
  if (hours >= 24) {
    d.setHours(0)
  } else {
    d.setHours(Math.floor(d.getHours() / hours) * hours)
  }
  while (d.getTime() < startMs) {
    if (hours >= 24) d.setDate(d.getDate() + 1)
    else d.setHours(d.getHours() + hours)
  }
  // Whole-day ticks step by `hours / 24` days from the first midnight.
  const stepDays = hours / 24
  while (d.getTime() <= endMs) {
    ticks.push(new Date(d))
    if (hours >= 24) d.setDate(d.getDate() + stepDays)
    else d.setHours(d.getHours() + hours)
  }
  return ticks
}

const niceStep = (span) => (span <= 4 ? 1 : span <= 8 ? 2 : 5)

// Line path that breaks on null values.
const linePath = (values, x, y) => {
  let d = ''
  let pen = false
  values.forEach(([t, v]) => {
    if (v == null) {
      pen = false
      return
    }
    d += `${pen ? 'L' : 'M'}${x(t).toFixed(1)},${y(v).toFixed(1)}`
    pen = true
  })
  return d
}

// Step path : each value holds until the next bucket, the last one until `endMs`.
const stepPath = (values, x, y, endMs) => {
  let d = ''
  let prev = null
  values.forEach(([t, v], i) => {
    if (v == null) {
      if (prev != null) d += `H${x(t).toFixed(1)}`
      prev = null
      return
    }
    if (prev == null) d += `M${x(t).toFixed(1)},${y(v).toFixed(1)}`
    else d += `H${x(t).toFixed(1)}V${y(v).toFixed(1)}`
    prev = v
    if (i === values.length - 1) d += `H${x(endMs).toFixed(1)}`
  })
  return d
}

function HistoryCard({ apiBase, vacationActive }) {
  const [range, setRange] = useState('24h')
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [loading, setLoading] = useState(true)
  const [overlays, setOverlays] = useState([])
  const [cursor, setCursor] = useState(null)
  const narrow = useIsNarrow()
  const [wrapRef, width] = useWidth()

  const load = useCallback(async (key, signal) => {
    try {
      const response = await fetch(`${apiBase}/history?range=${key}`, { signal })
      const body = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(body.error || `Erreur ${response.status}`)
      setData(body)
      setError(null)
    } catch (err) {
      if (err.name === 'AbortError') return
      setError(err.message || String(err))
    } finally {
      if (!signal?.aborted) setLoading(false)
    }
  }, [apiBase])

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    setCursor(null)
    load(range, controller.signal)
    const timer = setInterval(() => load(range, controller.signal), REFRESH_MS)
    return () => {
      controller.abort()
      clearInterval(timer)
    }
    // Reload when the vacation mode is switched, so its band follows.
  }, [range, load, vacationActive])

  const toggleOverlay = (name) =>
    setOverlays((current) => (current.includes(name) ? current.filter((n) => n !== name) : [...current, name]))

  // ---- geometry ---------------------------------------------------------
  const H = narrow ? 230 : 300
  const pad = narrow ? { l: 30, r: 8, t: 8, b: 28 } : { l: 40, r: 16, t: 10, b: 28 }

  const chart = useMemo(() => {
    if (!data || !width) return null
    const startMs = Date.parse(data.start)
    const endMs = Date.parse(data.end)
    const points = data.points.map((p) => ({ ...p, ms: Date.parse(p.t) }))
    const rooms = (data.rooms || []).filter((name) => overlays.includes(name))

    const values = []
    points.forEach((p) => {
      if (p.avg != null) values.push(p.avg)
      if (p.setpoint != null) values.push(p.setpoint)
      rooms.forEach((name) => p.rooms[name] != null && values.push(p.rooms[name]))
    })
    let lo = values.length ? Math.min(...values) : 18
    let hi = values.length ? Math.max(...values) : 22
    lo = Math.floor(lo - 0.3)
    hi = Math.ceil(hi + 0.3)
    if (hi - lo < 2) hi = lo + 2
    const step = niceStep(hi - lo)
    lo = Math.floor(lo / step) * step
    hi = Math.ceil(hi / step) * step

    const plotL = pad.l
    const plotR = width - pad.r
    const plotT = pad.t
    const plotB = H - pad.b
    const x = (ms) => plotL + ((ms - startMs) / (endMs - startMs)) * (plotR - plotL)
    const y = (v) => plotB - ((v - lo) / (hi - lo)) * (plotB - plotT)

    const yTicks = []
    for (let v = lo; v <= hi + 1e-9; v += step) yTicks.push(v)
    const xTicks = timeTicks(startMs, endMs, TICK_HOURS[data.range][narrow ? 1 : 0])
    // 'day' : every tick is a date ; 'mixed' (2 days) : midnight shows the date, the others the hour.
    const tickMode = data.range === '7d' || data.range === '30d' ? 'day' : data.range === '48h' ? 'mixed' : 'hour'

    const heating = data.heating.map((h) => [Math.max(Date.parse(h.start), startMs), Math.min(Date.parse(h.end), endMs)])
    const tempo = data.tempo.map((s) => ({ ...s, from: Date.parse(s.start), to: Date.parse(s.end) }))
    const vacation = (data.vacation || []).map((v) => ({
      from: Math.max(Date.parse(v.start), startMs),
      to: Math.min(Date.parse(v.end), endMs),
      offset: v.offset,
    })).filter((v) => v.to > v.from)
    const lastAvg = [...points].reverse().find((p) => p.avg != null)
    const hasSetpoint = points.some((p) => p.setpoint != null)

    return {
      startMs, endMs, points, rooms, x, y, plotL, plotR, plotT, plotB,
      yTicks, xTicks, tickMode, heating, tempo, vacation, lastAvg, hasSetpoint,
    }
  }, [data, width, overlays, narrow, H, pad.l, pad.r, pad.t, pad.b])

  // ---- pointer: hover on desktop, finger drag on mobile -------------------
  const onPointer = (e) => {
    if (!chart) return
    const rect = e.currentTarget.getBoundingClientRect()
    // The SVG is fluid : convert screen pixels to viewBox units.
    const px = (e.clientX - rect.left) * (width / rect.width)
    const ratio = (px - chart.plotL) / (chart.plotR - chart.plotL)
    const ms = chart.startMs + Math.min(1, Math.max(0, ratio)) * (chart.endMs - chart.startMs)
    let best = 0
    chart.points.forEach((p, i) => {
      if (Math.abs(p.ms - ms) < Math.abs(chart.points[best].ms - ms)) best = i
    })
    setCursor(best)
  }
  const onLeave = (e) => {
    if (e.pointerType === 'mouse') setCursor(null)
  }

  const reading = useMemo(() => {
    if (!chart || cursor == null || !chart.points[cursor]) return null
    const p = chart.points[cursor]
    const heatingOn = chart.heating.some(([s, e]) => p.ms >= s && p.ms < e)
    const segment = chart.tempo.find((s) => p.ms >= s.from && p.ms < s.to)
    const vacation = chart.vacation.find((v) => p.ms >= v.from && p.ms < v.to)
    const date = new Date(p.ms)
    return {
      p,
      heatingOn,
      tempo: segment ? segment.color : 'UNKNOWN',
      vacationOffset: vacation ? vacation.offset : null,
      when: `${dayLabel(date)} ${fmtHour(date)}`,
      rooms: chart.rooms.map((name) => [name, p.rooms[name]]),
    }
  }, [chart, cursor])

  // ---- rendering -----------------------------------------------------------
  const rangeSelector = (
    <div role="group" aria-label="Période affichée" className="flex gap-0.5 p-[3px] bg-slate-100 rounded-[10px] w-full md:w-auto">
      {RANGES.map((r) => (
        <button
          key={r.key}
          type="button"
          aria-pressed={range === r.key}
          onClick={() => setRange(r.key)}
          className={`flex-1 md:flex-none rounded-lg min-h-[44px] md:min-h-[36px] px-3.5 text-sm font-semibold transition-colors ${
            range === r.key ? 'bg-white text-primary-700 shadow' : 'text-slate-600 hover:bg-slate-200'
          }`}
        >
          {r.label}
        </button>
      ))}
    </div>
  )

  const legend = (
    <div className="flex flex-wrap gap-x-[18px] gap-y-2 text-xs md:text-[13px] text-slate-700">
      <span className="flex items-center gap-1.5">
        <span className="w-[18px] h-[3px] rounded-sm" style={{ background: COLORS.avg }} />
        Température moyenne
      </span>
      <span className="flex items-center gap-1.5">
        <span className="w-[18px] border-t-2 border-dashed" style={{ borderColor: COLORS.setpoint }} />
        Consigne appliquée
        {chart && !chart.hasSetpoint && <span className="text-slate-500">(pas encore de données)</span>}
      </span>
      <span className="flex items-center gap-1.5">
        <span className="w-3 h-3 rounded-[3px]" style={{ background: COLORS.heatBar }} />
        Chauffage actif
      </span>
      {chart && chart.vacation.length > 0 && (
        <span className="flex items-center gap-1.5">
          <span className="w-3.5 h-3.5 rounded-[3px] border border-violet-400"
            style={{ backgroundImage: `repeating-linear-gradient(135deg, ${COLORS.vacation}40 0 3px, ${COLORS.vacation}10 3px 6px)` }} />
          Mode vacances
        </span>
      )}
    </div>
  )

  const tooltip = reading && !narrow && (
    <div
      className="absolute pointer-events-none bg-white rounded-[10px] border border-slate-200 shadow-xl px-3 py-2.5 text-[13px] flex flex-col gap-[3px] min-w-[170px]"
      style={{
        top: 24,
        ...(chart.x(reading.p.ms) > width - 220
          ? { right: width - chart.x(reading.p.ms) + 14 }
          : { left: chart.x(reading.p.ms) + 14 }),
      }}
    >
      <strong className="text-slate-900">{reading.when}</strong>
      <Row label="Moyenne" value={`${fmtTemp(reading.p.avg)} °C`} />
      <Row label="Consigne" value={reading.p.setpoint == null ? '—' : `${fmtTemp(reading.p.setpoint)} °C`} />
      <Row label="Chauffage" value={reading.heatingOn ? 'ON' : 'OFF'} color={reading.heatingOn ? '#c2410c' : undefined} />
      <Row label="Tempo" value={tempoStyle(reading.tempo).name} color={tempoStyle(reading.tempo).tone} />
      {reading.vacationOffset != null && (
        <Row label="Vacances" value={`${fmtDegrees(reading.vacationOffset)} °C`} color={COLORS.vacation} />
      )}
      {reading.rooms.map(([name, v]) => (
        <Row key={name} label={name} value={`${fmtTemp(v)} °C`} swatch={roomColor(name)} />
      ))}
    </div>
  )

  const touchReadout = narrow && (
    <div className="flex items-start gap-2 bg-slate-50 border border-slate-200 rounded-[10px] px-2.5 py-2 text-[13px] text-slate-700 min-h-[38px]">
      <Hand className="w-4 h-4 text-slate-500 shrink-0 mt-0.5" aria-hidden="true" />
      {reading ? (
        <span aria-live="polite">
          <b>{reading.when}</b> · moy. <b>{fmtTemp(reading.p.avg)} °C</b>
          {reading.p.setpoint != null && <> · consigne {fmtTemp(reading.p.setpoint)}</>}
          {' · '}
          {reading.heatingOn ? <b className="text-orange-700">chauffe</b> : 'arrêt'}
          {' · '}Tempo {tempoStyle(reading.tempo).name.toLowerCase()}
          {reading.vacationOffset != null && <> · <b className="text-violet-700">vacances {fmtDegrees(reading.vacationOffset)}</b></>}
          {reading.rooms.map(([name, v]) => (
            <span key={name}> · {name.replace(/^Chambre /, '')} {fmtTemp(v)}</span>
          ))}
        </span>
      ) : (
        <span className="text-slate-500">Faites glisser le doigt sur le graphique pour lire une valeur</span>
      )}
    </div>
  )

  const svgLabel = `Température moyenne, consigne et périodes de chauffe sur ${RANGES.find((r) => r.key === range).label}`

  return (
    <section className="mt-6 bg-white rounded-2xl shadow-xl p-[18px] md:p-6 flex flex-col gap-3 md:gap-4">
      <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-3 md:gap-4">
        <h2 className="text-lg md:text-[22px] font-bold text-gray-800 flex items-center gap-2.5">
          <LineChart className="w-5 h-5 md:w-6 md:h-6 text-primary-500" aria-hidden="true" />
          Historique
          {loading && data && <RefreshCw className="w-4 h-4 text-slate-400 animate-spin" aria-label="Actualisation" />}
        </h2>
        {rangeSelector}
      </div>

      {!narrow && legend}
      {touchReadout}

      {error && (
        <div className="rounded-xl bg-red-50 border border-red-200 p-3 flex items-start gap-2">
          <AlertCircle className="w-5 h-5 text-red-500 shrink-0 mt-0.5" aria-hidden="true" />
          <p className="text-sm text-red-700 break-words">Historique indisponible : {error}</p>
        </div>
      )}

      <div ref={wrapRef} className="flex flex-col gap-2.5 min-w-0">
        {!chart && !error && (
          <div className="flex items-center justify-center text-slate-500 text-sm" style={{ height: H + 40 }}>
            <RefreshCw className="w-5 h-5 animate-spin mr-2" aria-hidden="true" />
            Chargement de l&apos;historique…
          </div>
        )}
        {chart && (
          <>
            <div className="relative">
              <svg
                width={width}
                height={H}
                viewBox={`0 0 ${width} ${H}`}
                role="img"
                aria-label={svgLabel}
                className="block select-none w-full h-auto"
                style={{ touchAction: 'pan-y' }}
                onPointerMove={onPointer}
                onPointerDown={onPointer}
                onPointerLeave={onLeave}
              >
                <defs>
                  <pattern id="vacation-hatch" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
                    <rect width="8" height="8" fill={COLORS.vacation} fillOpacity="0.04" />
                    <rect width="3" height="8" fill={COLORS.vacation} fillOpacity="0.14" />
                  </pattern>
                </defs>
                {chart.vacation.map((v) => (
                  <g key={`vac-${v.from}`}>
                    <rect x={chart.x(v.from)} y={chart.plotT} width={Math.max(1, chart.x(v.to) - chart.x(v.from))} height={chart.plotB - chart.plotT}
                      fill="url(#vacation-hatch)" />
                    <rect x={chart.x(v.from)} y={chart.plotT} width={Math.max(1, chart.x(v.to) - chart.x(v.from))} height="3" fill={COLORS.vacation} />
                  </g>
                ))}
                {chart.heating.map(([s, e], i) => (
                  <g key={i}>
                    <rect x={chart.x(s)} y={chart.plotT} width={Math.max(1, chart.x(e) - chart.x(s))} height={chart.plotB - chart.plotT}
                      fill={COLORS.heatBand} fillOpacity="0.14" />
                    <rect x={chart.x(s)} y={chart.plotB - 6} width={Math.max(1, chart.x(e) - chart.x(s))} height="6" rx="1" fill={COLORS.heatBar} />
                  </g>
                ))}
                {chart.yTicks.map((v) => (
                  <g key={v}>
                    <line x1={chart.plotL} x2={chart.plotR} y1={chart.y(v)} y2={chart.y(v)} stroke={COLORS.grid} />
                    <text x={chart.plotL - 8} y={chart.y(v) + 4} textAnchor="end" fontSize={narrow ? 11 : 12} fill={COLORS.axis}>{v}°</text>
                  </g>
                ))}
                {chart.xTicks.map((d) => {
                  const midnight = d.getHours() === 0 && d.getMinutes() === 0
                  const showDay = chart.tickMode === 'day' || (chart.tickMode === 'mixed' && midnight)
                  return (
                    <text key={d.getTime()} x={chart.x(d.getTime())} y={H - 10} textAnchor="middle"
                      fontSize={narrow ? 11 : 12} fontWeight={chart.tickMode === 'mixed' && midnight ? 600 : undefined} fill={COLORS.axis}>
                      {showDay ? fmtDay(d) : fmtHour(d)}
                    </text>
                  )
                })}
                <path
                  d={stepPath(chart.points.map((p) => [p.ms, p.setpoint]), chart.x, chart.y, chart.endMs)}
                  fill="none" stroke={COLORS.setpoint} strokeWidth="1.5" strokeDasharray="5 4"
                />
                {chart.rooms.map((name) => (
                  <path key={name}
                    d={linePath(chart.points.map((p) => [p.ms, p.rooms[name]]), chart.x, chart.y)}
                    fill="none" stroke={roomColor(name)} strokeWidth="1.6" strokeLinejoin="round" strokeLinecap="round"
                  />
                ))}
                <path
                  d={linePath(chart.points.map((p) => [p.ms, p.avg]), chart.x, chart.y)}
                  fill="none" stroke={COLORS.avg} strokeWidth="2.5" strokeLinejoin="round" strokeLinecap="round"
                />
                {chart.lastAvg && (
                  <circle cx={chart.x(chart.lastAvg.ms)} cy={chart.y(chart.lastAvg.avg)} r="4.5" fill={COLORS.avg} stroke="#fff" strokeWidth="2" />
                )}
                {reading && (
                  <g>
                    <line x1={chart.x(reading.p.ms)} x2={chart.x(reading.p.ms)} y1={chart.plotT} y2={chart.plotB} stroke={COLORS.avg} strokeOpacity="0.35" />
                    {reading.p.avg != null && (
                      <circle cx={chart.x(reading.p.ms)} cy={chart.y(reading.p.avg)} r="4" fill={COLORS.avg} stroke="#fff" strokeWidth="2" />
                    )}
                  </g>
                )}
              </svg>
              {tooltip}
            </div>

            <TempoBand chart={chart} width={width} narrow={narrow} />
          </>
        )}
      </div>

      {narrow && legend}

      {data && data.rooms && data.rooms.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[13px] text-slate-600 mr-1">Superposer une pièce :</span>
          {data.rooms.map((name) => {
            const active = overlays.includes(name)
            return (
              <button
                key={name}
                type="button"
                aria-pressed={active}
                onClick={() => toggleOverlay(name)}
                className={`flex items-center gap-1.5 min-h-[44px] md:min-h-[36px] px-3 rounded-full border text-[13px] transition-colors ${
                  active ? 'bg-slate-800 border-slate-800 text-white' : 'bg-white border-slate-300 text-slate-700 hover:bg-slate-50'
                }`}
              >
                <span className="w-2.5 h-2.5 rounded-[3px]" style={{ background: roomColor(name) }} />
                {narrow ? name.replace(/^Chambre /, '') : name}
              </button>
            )
          })}
        </div>
      )}
    </section>
  )
}

function Row({ label, value, color, swatch }) {
  return (
    <span className="flex justify-between gap-3.5">
      <span className="text-slate-600 flex items-center gap-1.5">
        {swatch && <span className="w-2.5 h-2.5 rounded-[3px]" style={{ background: swatch }} />}
        {label}
      </span>
      <b style={color ? { color } : undefined}>{value}</b>
    </span>
  )
}

function TempoBand({ chart, width, narrow }) {
  const h = narrow ? 38 : 40
  const barY = 18
  const barH = h - barY
  const summary = chart.tempo.map((s) => tempoStyle(s.color).name.toLowerCase()).join(', puis ')
  return (
    <svg width={width} height={h} viewBox={`0 0 ${width} ${h}`} role="img" aria-label={`Couleur du tarif Tempo : ${summary}`} className="block w-full h-auto">
      <text x={chart.plotL} y="12" fontSize="12" fontWeight="600" fill="#475569">Tarif Tempo</text>
      {chart.tempo.map((s) => {
        const style = tempoStyle(s.color)
        const x0 = chart.x(s.from) + 1
        const w = Math.max(0, chart.x(s.to) - chart.x(s.from) - 2)
        return (
          <g key={s.start}>
            <rect x={x0} y={barY} width={w} height={barH} rx="4" fill={style.fill}
              stroke={s.color === 'NORMAL' || s.color === 'UNKNOWN' ? style.border : 'none'} />
            {w > 44 && (
              <text x={x0 + w / 2} y={barY + barH / 2 + 4} textAnchor="middle" fontSize="12" fontWeight="600" fill={style.text}>
                {style.name}
              </text>
            )}
          </g>
        )
      })}
    </svg>
  )
}

export default HistoryCard
