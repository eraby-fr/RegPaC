// Shared helpers for the vacation mode (banner, header button, reminders).

export const VACATION_COLOR = '#7c3aed' // violet-600 : not the heating orange, nor Tempo blue

const MINUS = '−'

// 15.5 -> "15,5" ; -4 -> "−4,0"
export const fmtDegrees = (v) =>
  v == null
    ? '—'
    : v.toLocaleString('fr-FR', { minimumFractionDigits: 1, maximumFractionDigits: 1 }).replace('-', MINUS)

// Same rule as Backend/vacation.py : lowered, never below the floor, never raised.
export const lowered = (setpoint, offset, floor) => Math.max(setpoint + offset, Math.min(floor, setpoint))

const pad = (n) => String(n).padStart(2, '0')

// Date -> "YYYY-MM-DDTHH:mm" for <input type="datetime-local">, in local time.
export const toInputValue = (date) =>
  `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`

// Today + days, at 18:00.
export const returnIn = (days) => {
  const d = new Date()
  d.setDate(d.getDate() + days)
  d.setHours(18, 0, 0, 0)
  return d
}

// "mer. 9 déc. à 18:00"
export const fmtDateTime = (date) =>
  `${date.toLocaleDateString('fr-FR', { weekday: 'short', day: 'numeric', month: 'short' })} à ${date.toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' })}`

// Duration until `date` : "10 j 1 h", "5 h 20 min", "12 min".
export const fmtRemaining = (date, now = new Date()) => {
  const minutes = Math.max(0, Math.round((date - now) / 60000))
  const days = Math.floor(minutes / 1440)
  const hours = Math.floor((minutes % 1440) / 60)
  const mins = minutes % 60
  if (days > 0) return `${days} j${hours ? ` ${hours} h` : ''}`
  if (hours > 0) return `${hours} h${mins ? ` ${mins} min` : ''}`
  return `${mins} min`
}

// "dans 7 jours", "dans 5 h", "demain"... kept simple.
export const fmtIn = (date, now = new Date()) => {
  if (date <= now) return 'date passée'
  return `dans ${fmtRemaining(date, now)}`
}
