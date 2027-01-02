/**
 * Turning values into words: dates, lengths of time and counts.
 *
 * A date is always passed around as plain text, "2026-12-28", in the person's own time zone. That avoids
 * the usual bug where a Date object shifts a meal to the day before for people west of London.
 */

/** Date object to "YYYY-MM-DD" in local time. */
export function toDay(date) {
  const month = String(date.getMonth() + 1).padStart(2, '0')
  return `${date.getFullYear()}-${month}-${String(date.getDate()).padStart(2, '0')}`
}

/** "YYYY-MM-DD" to a Date object at local midnight. */
export function fromDay(day) {
  const [year, month, date] = day.split('-').map(Number)
  return new Date(year, month - 1, date)
}

/** Today as "YYYY-MM-DD". */
export const today = () => toDay(new Date())

/** Moves a day forwards, or backwards with a negative number. Counts calendar days, so clock changes don't matter. */
export function addDays(day, count) {
  const date = fromDay(day)
  date.setDate(date.getDate() + count)
  return toDay(date)
}

/** The Sunday that starts the week a day falls in. */
export const startOfWeek = (day) => addDays(day, -fromDay(day).getDay())

const SHORT_DATE = { weekday: 'short', month: 'short', day: 'numeric' }

/** A day in the reader's own language and order: "Mon, Dec 28". */
export const showDay = (day, options = SHORT_DATE) => fromDay(day).toLocaleDateString(undefined, options)

/** A day the way people say it: "today", "yesterday", or the date. Adds the year when it is far away. */
export function relativeDay(day) {
  const distance = Math.round((fromDay(day) - fromDay(today())) / 86_400_000)
  if (distance === 0) return 'today'
  if (distance === 1) return 'tomorrow'
  if (distance === -1) return 'yesterday'
  return showDay(day, Math.abs(distance) > 300 ? { month: 'short', day: 'numeric', year: 'numeric' } : SHORT_DATE)
}

/**
 * The local day of a moment the server recorded. The server writes those in universal time, so at 8 in the
 * evening in New York its date is already tomorrow's.
 * @param {string} moment For example "2026-12-29 01:04:00".
 */
export const dayOf = (moment) => toDay(new Date(`${moment.replace(' ', 'T')}Z`))

/** Minutes to "45 min" or "1 hr 35 min". Empty for missing times. */
export function showMinutes(minutes) {
  if (!minutes) return ''
  if (minutes < 60) return `${minutes} min`
  const rest = minutes % 60
  return `${Math.floor(minutes / 60)} hr${rest ? ` ${rest} min` : ''}`
}

/** "1 recipe", "2 recipes". Pass the plural when adding an s isn't enough. */
export const plural = (count, one, many = `${one}s`) => `${Number(count).toLocaleString()} ${count === 1 ? one : many}`

/** First letter in upper case, for standard names shown at the start of a line. */
export const capital = (text) => (text ? text[0].toUpperCase() + text.slice(1) : '')

/** A size in words: "3.2 MB". */
export const showSize = (bytes) =>
  bytes < 1_048_576
    ? `${Math.max(1, Math.round(bytes / 1024))} KB`
    : bytes < 1_073_741_824
      ? `${(bytes / 1_048_576).toFixed(bytes < 10_485_760 ? 1 : 0)} MB`
      : `${(bytes / 1_073_741_824).toFixed(1)} GB`
