import { AlertCircle, Zap } from 'lucide-react'
import { getTempoStatusLabel, tempoStyle } from './tempo'

function TempoDay({ label, color, status }) {
  const style = tempoStyle(color)
  const statusLabel = getTempoStatusLabel(status)
  return (
    <div
      className="rounded-xl px-3 md:px-4 py-2 flex items-center justify-between gap-2 min-w-0 border"
      style={{ background: style.fill, color: style.text, borderColor: style.border }}
    >
      <div className="flex flex-col min-w-0">
        <span className="text-xs font-semibold">{label}</span>
        <b className="text-lg md:text-xl leading-tight">{style.name}</b>
        {statusLabel && <span className="text-[11px] leading-tight opacity-90">{statusLabel}</span>}
      </div>
      <span className="text-xs text-right">{style.tariff}</span>
    </div>
  )
}

function TempoStrip({ tempo, tempoError, formatTimestamp }) {
  const apiLine = tempo.last_update
    ? `API interrogée à ${formatTimestamp(tempo.last_update.replace(' ', 'T'))}${tempo.stale ? ' — donnée périmée' : ''}`
    : 'API jamais interrogée avec succès'

  return (
    <section className="mt-6 bg-white rounded-2xl shadow-xl px-3.5 py-3 md:px-5">
      <div className="grid grid-cols-[1fr_auto] md:flex md:items-center gap-x-5 gap-y-2.5">
        <h2 className="text-base md:text-lg font-bold text-gray-800 flex items-center gap-2 whitespace-nowrap">
          <Zap className="w-5 h-5 text-yellow-600" aria-hidden="true" />
          Tarification Tempo
        </h2>
        <span className="md:order-last text-xs text-gray-500 whitespace-nowrap self-center text-right">{apiLine}</span>
        <div className="col-span-2 md:flex-1 grid grid-cols-2 gap-2 md:gap-3">
          <TempoDay label="Aujourd'hui" color={tempo.today} status={tempo.today_status} />
          <TempoDay label="Demain" color={tempo.tomorrow} status={tempo.tomorrow_status} />
        </div>
      </div>
      {tempoError && (
        <div className="mt-3 rounded-xl bg-red-50 border border-red-200 p-3 flex items-start gap-2">
          <AlertCircle className="w-5 h-5 text-red-500 shrink-0 mt-0.5" aria-hidden="true" />
          <p className="text-sm text-red-700">{tempoError}</p>
        </div>
      )}
    </section>
  )
}

export default TempoStrip
