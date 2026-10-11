/** "2026-10-11T13:15:35" → "11 Oct, 1:15 pm" (and how many days ago) */
export function describeScrapedAt(iso: string): { label: string, daysAgo: number } {
  const d = new Date(iso)
  if (!iso || isNaN(d.getTime())) return { label: '', daysAgo: 0 }
  const label = d.toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' })
  const daysAgo = Math.floor((Date.now() - d.getTime()) / 86_400_000)
  return { label, daysAgo }
}

// '919876543210' / '+91 98765-43210' → '9876543210' (for values saved before this box existed)
export const toTenDigits = (v: string) => {
  const d = (v || '').replace(/\D/g, '')
  return d.length === 12 && d.startsWith('91') ? d.slice(2) : d.slice(0, 10)
}
