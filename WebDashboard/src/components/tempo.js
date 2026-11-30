// Tempo colours, shared by the Tempo strip and the history chart.
export const TEMPO_STYLES = {
  LOW: { name: 'Bleu', tariff: 'Tarif bas', fill: '#2563eb', text: '#ffffff', border: '#2563eb', tone: '#1d4ed8' },
  NORMAL: { name: 'Blanc', tariff: 'Tarif normal', fill: '#f1f5f9', text: '#1f2937', border: '#94a3b8', tone: '#475569' },
  HIGH: { name: 'Rouge', tariff: 'Tarif élevé', fill: '#dc2626', text: '#ffffff', border: '#dc2626', tone: '#b91c1c' },
  UNKNOWN: { name: 'Inconnu', tariff: 'Couleur inconnue', fill: '#e2e8f0', text: '#334155', border: '#cbd5e1', tone: '#475569' },
}

export const tempoStyle = (color) => TEMPO_STYLES[color] || TEMPO_STYLES.UNKNOWN

// An UNKNOWN colour used to be indistinguishable from an outage. The backend
// says why, so show it.
export const getTempoStatusLabel = (status) => {
  switch (status) {
    case 'NOT_PUBLISHED':
      return 'Couleur pas encore publiée par EDF'
    case 'FETCH_ERROR':
      return 'API Tempo injoignable'
    case 'STALE':
      return 'Donnée périmée, rafraîchissement en échec'
    case 'NEVER_FETCHED':
      return 'Jamais récupérée depuis le démarrage'
    default:
      return null
  }
}
