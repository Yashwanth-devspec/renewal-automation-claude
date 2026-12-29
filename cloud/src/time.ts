import type { Slot } from './types';

const IST_MIN = 330; // UTC+05:30
const DAY_MS = 86_400_000;

/** A Date shifted so its UTC fields read as IST wall-clock time. */
const shifted = (now: Date): Date => new Date(now.getTime() + IST_MIN * 60_000);
const ymd = (d: Date): string => d.toISOString().slice(0, 10);
const parseYmd = (s: string): Date => new Date(`${s}T00:00:00Z`);

export const istDate = (now: Date): string => ymd(shifted(now));
export const istMonth = (now: Date): string => istDate(now).slice(0, 7);
export const daysBetween = (from: string, to: string): number =>
  Math.round((parseYmd(to).getTime() - parseYmd(from).getTime()) / DAY_MS);
export const addDays = (day: string, n: number): string => ymd(new Date(parseYmd(day).getTime() + n * DAY_MS));

/** IST minutes since midnight. */
const istMinutes = (now: Date): number => {
  const s = shifted(now);
  return s.getUTCHours() * 60 + s.getUTCMinutes();
};

export function inCallingWindow(now: Date, noSundayCalls: boolean): boolean {
  const m = istMinutes(now);
  if (m < 10 * 60 || m >= 19 * 60) return false;
  return !(noSundayCalls && shifted(now).getUTCDay() === 0);
}

export const SLOTS: readonly Slot[] = ['morning', 'lunch', 'evening'];
const SLOT_START_MIN: Record<Slot, number> = { morning: 10 * 60, lunch: 12 * 60, evening: 16 * 60 };

export function slotOf(now: Date): Slot | null {
  const m = istMinutes(now);
  if (m < 10 * 60 || m >= 19 * 60) return null;
  if (m < 12 * 60) return 'morning';
  if (m < 16 * 60) return 'lunch';
  return 'evening';
}

/** Minutes since midnight when a retry goes out. Evening retries wait until people are home from work. */
export const EVENING_TRY_MIN = 17 * 60 + 30;
const RETRY_MIN: Record<Slot, number> = { morning: 10 * 60 + 30, lunch: 12 * 60 + 30, evening: EVENING_TRY_MIN };

/** The instant retries for this slot start on an IST day. */
export function slotStart(day: string, slot: Slot): Date {
  return new Date(parseYmd(day).getTime() + (RETRY_MIN[slot] - IST_MIN) * 60_000);
}

const WEEKDAYS = ['sunday', 'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday'];
const MONTHS = ['january', 'february', 'march', 'april', 'may', 'june', 'july', 'august',
  'september', 'october', 'november', 'december'];

function monthIndex(word: string): number {
  const w = word.toLowerCase();
  return MONTHS.findIndex((m) => m === w || (w.length >= 3 && m.startsWith(w)));
}

function validDay(y: number, m: number, d: number): string | null {
  const dt = new Date(Date.UTC(y, m, d));
  return dt.getUTCMonth() === m && dt.getUTCDate() === d ? ymd(dt) : null;
}

/** Day words the agent sometimes leaves in the customer's language. */
const LOCAL_DAYS: [RegExp, string][] = [
  [/ఎల్లుండి|ನಾಡಿದ್ದು|परसों/g, 'day after tomorrow'],
  [/రేపు|ನಾಳೆ|कल/g, 'tomorrow'],
  [/ఈ ?రోజు|ఇవాళ|ಇವತ್ತು|ಇಂದು|आज/g, 'today'],
];

/** Date phrases as the agent returns them → YYYY-MM-DD relative to the call day; else null. "Today or tomorrow" is the
 * later day, so nobody is chased before they said they would pay. "29 and 30" is two answers and is never guessed. */
export function resolveSpokenDate(text: string, callDay: string): string | null {
  let t = (text || '').trim().toLowerCase().replace(/[,.]/g, ' ');
  for (const [word, english] of LOCAL_DAYS) t = t.replace(word, ` ${english} `);
  t = t.replace(/\s+/g, ' ').trim().replace(/\b(day after tomorrow|tomorrow|today) (?=today|tomorrow|day after)/g, '$1 or ');
  const parts = t.split(/\s+or\s+|\s*\/\s*/).filter(Boolean);
  if (parts.length < 2) return oneDate(t, callDay);
  const days = parts.map((p) => oneDate(p, callDay));
  return days.every((d) => d !== null) ? (days as string[]).sort()[days.length - 1] : null;
}

function oneDate(text: string, callDay: string): string | null {
  const t = text.replace(/^(?:by|on|before|around|this|coming) /, '').replace(/ (?:morning|afternoon|evening|night|itself|only)$/, '')
    .replace(/^(\d{1,2}(?:st|nd|rd|th)?) of /, '$1 ').replace(/^((?:\d{1,2}(?:st|nd|rd|th)? [a-z]+)|(?:[a-z]+ \d{1,2}(?:st|nd|rd|th)?)) \d{4}$/, '$1');
  if (!t) return null;
  if (/^\d{4}-\d{2}-\d{2}$/.test(t)) {
    const [yy, mm, dd] = t.split('-').map(Number);
    return validDay(yy, mm - 1, dd);
  }
  if (t === 'today') return callDay;
  if (t === 'tomorrow') return addDays(callDay, 1);
  if (t === 'day after tomorrow') return addDays(callDay, 2);

  const wd = WEEKDAYS.indexOf(t);
  if (wd >= 0) {
    const today = parseYmd(callDay).getUTCDay();
    return addDays(callDay, ((wd - today + 7) % 7) || 7);
  }

  const [y, mo, d] = callDay.split('-').map(Number);
  const nth = /^(\d{1,2})(st|nd|rd|th)?$/.exec(t);
  if (nth) {
    const day = Number(nth[1]);
    const thisMonth = validDay(y, mo - 1, day);
    if (thisMonth && day >= d) return thisMonth;
    return validDay(mo === 12 ? y + 1 : y, mo % 12, day);
  }

  const dm = /^(\d{1,2})(?:st|nd|rd|th)? ([a-z]+)$/.exec(t) ?? null;
  const md = /^([a-z]+) (\d{1,2})(?:st|nd|rd|th)?$/.exec(t) ?? null;
  const dayNum = dm ? Number(dm[1]) : md ? Number(md[2]) : 0;
  const mIdx = dm ? monthIndex(dm[2]) : md ? monthIndex(md[1]) : -1;
  if (mIdx >= 0 && dayNum) {
    const thisYear = validDay(y, mIdx, dayNum);
    if (thisYear && thisYear >= callDay) return thisYear;
    return validDay(y + 1, mIdx, dayNum);
  }
  return null;
}

const MONTH_ABBR = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
/** '2026-12-25' → '25 Dec' (or '25 Dec 2026'). */
export function dayLabel(ymd: string, withYear = false): string {
  const label = `${Number(ymd.slice(8, 10))} ${MONTH_ABBR[Number(ymd.slice(5, 7)) - 1] ?? ''}`;
  return withYear ? `${label} ${ymd.slice(0, 4)}` : label;
}

const WEEKDAY_ABBR = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];

/** "Mon, 21 Dec 2026" — how a date is said aloud, with its weekday. */
export function weekdayLabel(ymd: string): string {
  const wd = WEEKDAY_ABBR[new Date(`${ymd}T00:00:00Z`).getUTCDay()] ?? '';
  return `${wd}, ${dayLabel(ymd, true)}`;
}

/**
 * A callback time from the agent. A zone-less date-time is IST (customers speak IST); a bare
 * "17:00" / "5 pm" / "5:30pm" is that time on the call's IST day. Null when unreadable.
 */
export function parseCallbackAt(raw: string, callAt: Date): Date | null {
  const v = raw.trim();
  const bare = /^(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?$/i.exec(v);
  if (bare) {
    let h = Number(bare[1]);
    const m = Number(bare[2] ?? 0);
    const ap = bare[3]?.toLowerCase();
    if (ap === 'pm' && h < 12) h += 12;
    if (ap === 'am' && h === 12) h = 0;
    if (h > 23 || m > 59 || (!ap && !bare[2])) return null;
    const t = Date.parse(`${istDate(callAt)}T${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:00+05:30`);
    return Number.isNaN(t) ? null : new Date(t);
  }
  const local = /^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)$/.exec(v);
  const t = Date.parse(local ? `${local[1]}T${local[2]}+05:30` : v);
  return Number.isNaN(t) ? null : new Date(t);
}

/** Earliest possible cron check, before queue limits and final eligibility checks. */
export function nextCallCheck(now: Date, noSunday: boolean, preferred: Slot, retry: string | null): Date {
  const tick = 300000;
  const earliest = Math.max((Math.floor(+now / tick) + 1) * tick,
    retry ? Math.ceil(Date.parse(retry) / tick) * tick : 0);
  const day = istDate(new Date(earliest));
  const start = SLOT_START_MIN[retry ? 'morning' : preferred];
  for (let i = 0; i < 3; i++) {
    const opening = +parseYmd(day) + i * DAY_MS + (start - IST_MIN) * 60000;
    const candidate = new Date(Math.max(earliest, opening));
    if (inCallingWindow(candidate, noSunday)) return candidate;
  }
  throw new Error('Invalid calling window');
}
