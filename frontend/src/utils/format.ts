/** "2026-10-11T13:15:35" → "11 Oct, 1:15 pm" (and how many days ago) */
export function describeScrapedAt(iso: string): { label: string, daysAgo: number } {
  const d = new Date(iso)
  if (!iso || isNaN(d.getTime())) return { label: '', daysAgo: 0 }
  const label = d.toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' })
  const daysAgo = Math.floor((Date.now() - d.getTime()) / 86_400_000)
  return { label, daysAgo }
}
