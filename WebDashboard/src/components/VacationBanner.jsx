import { useEffect, useState } from 'react'
import { AlertCircle, ArrowRight, Info, Luggage, Minus, Pencil, Plus, Power, RefreshCw, X } from 'lucide-react'
import { fmtDateTime, fmtDegrees, fmtIn, fmtRemaining, lowered, returnIn, toInputValue } from './vacation'

const SHORTCUTS = [
  { days: 3, label: '+3 j' },
  { days: 7, label: '+1 sem.' },
  { days: 14, label: '+2 sem.' },
]

// Header button : opens the banner, and shows when the mode is on.
export function VacationButton({ vacation, open, onClick }) {
  const active = Boolean(vacation?.active)
  const style = active
    ? 'bg-violet-600 border border-violet-600 text-white shadow-lg shadow-violet-600/30 hover:bg-violet-700'
    : open
      ? 'bg-violet-50 border-2 border-violet-400 text-violet-700 shadow-md'
      : 'bg-white border border-slate-200 text-slate-700 shadow-md hover:bg-slate-50'
  const title = active
    ? `Mode vacances actif (${fmtDegrees(vacation.offset)} °C jusqu'au ${fmtDateTime(new Date(vacation.end))})`
    : 'Mode vacances'
  return (
    <button
      type="button"
      onClick={onClick}
      title={title}
      aria-label={title}
      aria-expanded={open}
      className={`relative shrink-0 flex items-center justify-center gap-2 rounded-xl font-semibold text-sm w-11 h-11 md:w-auto md:px-4 transition-colors ${style}`}
    >
      <Luggage className={`w-5 h-5 ${active || open ? '' : 'text-violet-600'}`} aria-hidden="true" />
      <span className="hidden md:inline">Vacances</span>
      {active && (
        <>
          <span className="hidden md:inline ml-0.5 px-1.5 py-0.5 rounded-md bg-white/20 text-xs tabular-nums">
            {fmtDegrees(vacation.offset)} °C
          </span>
          <span className="absolute -top-1 -right-1 w-3.5 h-3.5 rounded-full bg-emerald-400 ring-2 ring-white" aria-hidden="true" />
        </>
      )}
    </button>
  )
}

function Label({ children }) {
  return <div className="text-xs font-semibold uppercase tracking-wide text-slate-500 mb-2">{children}</div>
}

function ErrorLine({ message }) {
  if (!message) return null
  return (
    <div className="mt-4 rounded-xl bg-red-50 border border-red-200 p-3 flex items-start gap-2">
      <AlertCircle className="w-5 h-5 text-red-500 shrink-0 mt-0.5" aria-hidden="true" />
      <p className="text-sm text-red-700 break-words">{message}</p>
    </div>
  )
}

// Configuration : offset, return date, preview ; activates or saves.
function VacationForm({ vacation, setpoints, apiBase, onCancel, onSaved }) {
  const editing = Boolean(vacation.active)
  const range = vacation.offset_range || { min: -10, max: -0.5, step: 0.5 }
  const [offset, setOffset] = useState(editing ? vacation.offset : vacation.default_offset ?? -4)
  const [end, setEnd] = useState(() => toInputValue(editing ? new Date(vacation.end) : returnIn(7)))
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState(null)

  const endDate = end ? new Date(end) : null
  const endValid = endDate && !Number.isNaN(endDate.getTime()) && endDate > new Date()
  const floor = vacation.min_setpoint ?? 12

  const step = (delta) => {
    const next = Math.round((offset + delta) / range.step) * range.step
    setOffset(Math.min(range.max, Math.max(range.min, next)))
  }

  const submit = async () => {
    if (!endValid) {
      setError('Choisissez une date de retour dans le futur.')
      return
    }
    setSaving(true)
    setError(null)
    try {
      const response = await fetch(`${apiBase}/vacation`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        // ISO with the UTC offset : the backend does not have to guess the browser's timezone.
        body: JSON.stringify({ offset, end: endDate.toISOString() }),
      })
      const body = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(body.error || `Erreur ${response.status}`)
      onSaved(body)
    } catch (err) {
      setError(`Impossible d'enregistrer le mode vacances : ${err.message || err}`)
    } finally {
      setSaving(false)
    }
  }

  const previewRow = (dot, name, from) => (
    <div className="flex items-center justify-between gap-3">
      <span className="flex items-center gap-2 text-sm text-slate-700">
        <span className={`w-2.5 h-2.5 rounded-full ${dot}`} />
        {name}
      </span>
      <span className="tabular-nums text-sm whitespace-nowrap">
        <span className="text-slate-400 line-through">{fmtDegrees(from)} °C</span>{' '}
        <ArrowRight className="w-3.5 h-3.5 inline text-slate-400" aria-hidden="true" />{' '}
        <b className="text-violet-700 text-base">{fmtDegrees(lowered(from, offset, floor))} °C</b>
      </span>
    </div>
  )

  return (
    <section className="mb-6 bg-white rounded-2xl shadow-xl border-2 border-violet-200 p-[18px] md:p-6" aria-label="Mode vacances">
      <div className="flex items-start justify-between gap-3 mb-4 md:mb-5">
        <div className="flex items-center gap-3">
          <div className="w-11 h-11 rounded-xl bg-violet-100 text-violet-700 grid place-items-center shrink-0">
            <Luggage className="w-6 h-6" aria-hidden="true" />
          </div>
          <div>
            <h2 className="text-xl font-bold text-gray-800">Mode vacances</h2>
            <p className="text-sm text-gray-500">Abaisse toutes les consignes jusqu&apos;à votre retour.</p>
          </div>
        </div>
        <button type="button" onClick={onCancel} className="w-11 h-11 grid place-items-center rounded-lg hover:bg-gray-100 text-gray-500 shrink-0" title="Fermer">
          <X className="w-5 h-5" />
        </button>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-3 gap-4 md:gap-5">
        <div className="rounded-xl border border-violet-100 bg-gradient-to-br from-violet-50 to-white p-4">
          <Label>Décalage des consignes</Label>
          <div className="flex items-center justify-between md:justify-center gap-4">
            <button type="button" onClick={() => step(-range.step)} disabled={offset <= range.min}
              className="w-11 h-11 grid place-items-center rounded-full bg-violet-100 hover:bg-violet-200 text-violet-700 disabled:opacity-40 transition-colors"
              title={`Diminuer de ${fmtDegrees(range.step)} °C`}>
              <Minus className="w-5 h-5" />
            </button>
            <div className="text-4xl font-bold text-violet-700 tabular-nums" aria-live="polite">{fmtDegrees(offset)} °C</div>
            <button type="button" onClick={() => step(range.step)} disabled={offset >= range.max}
              className="w-11 h-11 grid place-items-center rounded-full bg-violet-100 hover:bg-violet-200 text-violet-700 disabled:opacity-40 transition-colors"
              title={`Augmenter de ${fmtDegrees(range.step)} °C`}>
              <Plus className="w-5 h-5" />
            </button>
          </div>
          <p className="text-xs text-slate-500 text-center mt-2">
            par pas de {fmtDegrees(range.step)} °C · de {fmtDegrees(range.max)} à {fmtDegrees(range.min)} °C
          </p>
        </div>

        <div className="rounded-xl border border-slate-200 bg-slate-50 p-4">
          <Label>Fin du mode (retour)</Label>
          <input
            type="datetime-local"
            value={end}
            min={toInputValue(new Date())}
            onChange={(e) => setEnd(e.target.value)}
            aria-label="Date et heure de retour"
            className="w-full h-11 rounded-xl border border-slate-300 bg-white px-3 text-[15px] text-slate-800 focus:outline-none focus:ring-2 focus:ring-violet-400"
          />
          <div className="flex flex-wrap gap-2 mt-3">
            {SHORTCUTS.map((s) => {
              const value = toInputValue(returnIn(s.days))
              const selected = value === end
              return (
                <button key={s.days} type="button" onClick={() => setEnd(value)} aria-pressed={selected}
                  className={`min-h-[44px] md:min-h-[36px] px-3 rounded-full border text-[13px] transition-colors ${
                    selected ? 'border-violet-400 bg-violet-50 text-violet-700 font-semibold' : 'border-slate-300 bg-white text-slate-600 hover:bg-slate-100'
                  }`}>
                  {s.label}
                </button>
              )
            })}
          </div>
          <p className={`text-xs mt-2 ${endValid ? 'text-slate-500' : 'text-red-600 font-semibold'}`}>
            {endValid ? `Retour ${fmtDateTime(endDate)}, ${fmtIn(endDate)}` : 'Choisissez une date de retour dans le futur'}
          </p>
        </div>

        <div className="rounded-xl border border-slate-200 p-4">
          <Label>Consignes pendant les vacances</Label>
          <div className="flex flex-col gap-2">
            {previewRow('bg-orange-500', 'Heures Creuses', setpoints.off_peak_temp)}
            {previewRow('bg-green-500', 'Heures Pleines', setpoints.full_cost_temp)}
            <p className="text-xs text-slate-500 flex items-start gap-1.5 mt-1">
              <Info className="w-3.5 h-3.5 shrink-0 mt-0.5" aria-hidden="true" />
              Les règles Tempo continuent de s&apos;appliquer. Plancher hors-gel : {fmtDegrees(floor)} °C.
            </p>
          </div>
        </div>
      </div>

      <ErrorLine message={error} />

      <div className="flex flex-col-reverse gap-2 mt-4 md:flex-row md:justify-end md:gap-3 md:mt-5">
        <button type="button" onClick={onCancel} className="w-full md:w-auto min-h-[44px] px-5 rounded-xl text-slate-600 font-semibold hover:bg-slate-100">
          Annuler
        </button>
        <button type="button" onClick={submit} disabled={saving}
          className="w-full md:w-auto min-h-[44px] px-5 rounded-xl bg-violet-600 hover:bg-violet-700 disabled:opacity-60 text-white font-semibold shadow-md shadow-violet-600/30 flex items-center justify-center gap-2">
          {saving ? <RefreshCw className="w-5 h-5 animate-spin" aria-hidden="true" /> : <Power className="w-5 h-5" aria-hidden="true" />}
          {editing ? 'Enregistrer' : 'Activer le mode vacances'}
        </button>
      </div>
    </section>
  )
}

function Tile({ label, value, sub }) {
  return (
    <div className="rounded-xl p-3 md:p-4 bg-white/[0.12]">
      <div className="text-xs font-semibold uppercase tracking-wide text-violet-100">{label}</div>
      <div className="text-xl md:text-2xl font-bold leading-tight mt-1 tabular-nums">{value}</div>
      {sub && <div className="text-xs text-violet-100 mt-0.5">{sub}</div>}
    </div>
  )
}

// Mode on : what is applied, until when, and the way out.
function VacationStatus({ vacation, setpoints, apiBase, onClose, onEdit, onDeactivated }) {
  const [confirming, setConfirming] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [now, setNow] = useState(() => new Date())

  useEffect(() => {
    const timer = setInterval(() => setNow(new Date()), 60000)
    return () => clearInterval(timer)
  }, [])

  const end = new Date(vacation.end)
  const started = vacation.started_at ? new Date(vacation.started_at) : null
  const progress = started && end > started ? Math.min(1, Math.max(0, (now - started) / (end - started))) : 0
  const effective = vacation.effective || {}

  const deactivate = async () => {
    setBusy(true)
    setError(null)
    try {
      const response = await fetch(`${apiBase}/vacation`, { method: 'DELETE' })
      const body = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(body.error || `Erreur ${response.status}`)
      onDeactivated(body)
    } catch (err) {
      setError(`Impossible de désactiver le mode vacances : ${err.message || err}`)
      setBusy(false)
    }
  }

  return (
    <section className="mb-6 rounded-2xl shadow-xl text-white bg-gradient-to-br from-violet-600 to-indigo-600 p-[18px] md:p-6" aria-label="Mode vacances actif">
      <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
        <div className="flex items-start gap-3">
          <div className="w-12 h-12 rounded-xl grid place-items-center shrink-0 bg-white/[0.18]">
            <Luggage className="w-7 h-7" aria-hidden="true" />
          </div>
          <div className="flex-1 min-w-0">
            <h2 className="text-xl font-bold flex items-center gap-2 flex-wrap">
              Mode vacances actif
              <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full bg-emerald-400 text-emerald-950 text-xs font-bold">
                <span className="w-1.5 h-1.5 rounded-full bg-emerald-900 animate-pulse" aria-hidden="true" />
                ACTIF
              </span>
            </h2>
            <p className="text-sm text-violet-100">
              {started && <>Activé le {fmtDateTime(started)} · </>}
              retour dans <b className="text-white">{fmtRemaining(end, now)}</b>
            </p>
          </div>
          <button type="button" onClick={onClose} className="md:hidden w-11 h-11 -mt-1 -mr-2 grid place-items-center rounded-lg hover:bg-white/15 shrink-0" title="Masquer le bandeau">
            <X className="w-5 h-5" />
          </button>
        </div>

        {confirming && <p className="md:hidden -mb-2 text-sm font-semibold text-center">Revenir aux consignes normales ?</p>}
        <div className="flex gap-2 w-full md:w-auto">
          {confirming ? (
            <>
              <span className="hidden md:flex items-center text-sm font-semibold mr-1">Revenir aux consignes normales ?</span>
              <button type="button" onClick={() => setConfirming(false)} disabled={busy}
                className="flex-1 md:flex-none min-h-[44px] px-4 rounded-xl font-semibold bg-white/[0.15] hover:bg-white/25">
                Annuler
              </button>
              <button type="button" onClick={deactivate} disabled={busy}
                className="flex-1 md:flex-none min-h-[44px] px-4 rounded-xl bg-white text-violet-700 font-semibold flex items-center justify-center gap-2 shadow">
                {busy ? <RefreshCw className="w-4 h-4 animate-spin" aria-hidden="true" /> : <Power className="w-4 h-4" aria-hidden="true" />}
                Confirmer
              </button>
            </>
          ) : (
            <>
              <button type="button" onClick={onEdit}
                className="flex-1 md:flex-none min-h-[44px] px-4 rounded-xl font-semibold flex items-center justify-center gap-2 bg-white/[0.15] hover:bg-white/25">
                <Pencil className="w-4 h-4" aria-hidden="true" />
                Modifier
              </button>
              <button type="button" onClick={() => setConfirming(true)}
                className="flex-1 md:flex-none min-h-[44px] px-4 rounded-xl bg-white text-violet-700 font-semibold flex items-center justify-center gap-2 shadow">
                <Power className="w-4 h-4" aria-hidden="true" />
                Désactiver
              </button>
            </>
          )}
          <button type="button" onClick={onClose} className="hidden md:grid w-11 h-11 place-items-center rounded-lg hover:bg-white/15" title="Masquer le bandeau">
            <X className="w-5 h-5" />
          </button>
        </div>
      </div>

      <div className="grid grid-cols-2 gap-2 mt-4 md:grid-cols-4 md:gap-3 md:mt-5">
        <Tile label="Décalage" value={`${fmtDegrees(vacation.offset)} °C`} />
        <Tile
          label="Retour prévu"
          value={end.toLocaleDateString('fr-FR', { weekday: 'short', day: 'numeric', month: 'short' })}
          sub={`à ${end.toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' })}`}
        />
        <Tile label="Heures Creuses" value={`${fmtDegrees(effective.off_peak_temp)} °C`} sub={`au lieu de ${fmtDegrees(setpoints.off_peak_temp)} °C`} />
        <Tile label="Heures Pleines" value={`${fmtDegrees(effective.full_cost_temp)} °C`} sub={`au lieu de ${fmtDegrees(setpoints.full_cost_temp)} °C`} />
      </div>

      {started && (
        <div className="mt-4">
          <div className="h-2 rounded-full overflow-hidden bg-white/[0.22]" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(progress * 100)} aria-label="Avancement de la période de vacances">
            <div className="h-full bg-white rounded-full" style={{ width: `${progress * 100}%` }} />
          </div>
          <div className="flex justify-between text-[11px] text-violet-100 mt-1">
            <span>{started.toLocaleDateString('fr-FR', { day: 'numeric', month: 'short' })}</span>
            <span>{fmtDateTime(end)}</span>
          </div>
        </div>
      )}

      {error && (
        <div className="mt-4 rounded-xl bg-white text-red-700 p-3 flex items-start gap-2 text-sm">
          <AlertCircle className="w-5 h-5 text-red-500 shrink-0" aria-hidden="true" />
          <span className="break-words">{error}</span>
        </div>
      )}
    </section>
  )
}

// mode : 'config' (activate, or edit when the mode is on) | 'status'
function VacationBanner({ mode, ...props }) {
  if (!props.vacation) return null
  if (mode === 'config') return <VacationForm {...props} />
  if (mode === 'status' && props.vacation.active) return <VacationStatus {...props} />
  return null
}

export default VacationBanner
