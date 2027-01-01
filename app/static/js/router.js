/**
 * Page addresses. Turns "/recipe/12" into a call to the right page function, without reloading the site.
 *
 * A page function has this shape:
 *
 *   async function page(root, params, ...idsFromTheAddress) { ...; return cleanup }
 *
 * `root` is an empty element to draw into. It isn't on screen until the function finishes, so a slow page
 * never appears half drawn. `params` is the part after "?", with one extra: `params.isOpen()` tells whether
 * the page is still the current one. Check it after waiting for something, before changing the address.
 * `params.place` is a small object a page can keep notes in. It is empty on a first visit, and still there when the
 * person returns with the Back button.
 * The optional `cleanup` function runs when the person leaves the page.
 */
import { fill, h } from './dom.js'

const main = document.getElementById('main')

let routes = []
let hooks = {}
let visit = 0 // goes up with every page opened; an older number means that page is no longer wanted
let leavePage = null // cleanup function of the page on screen
let hasUnsavedChanges = null // set by forms through guardLeaving()
let currentAddress = location.pathname + location.search

/** Per entry in the browser's history: how far it was scrolled, and what the page wants to remember. */
const places = new Map()
let entry = 0 // the history entry on screen
let lastEntry = 0
/** What is remembered for a page in the history, by its number: how far it was scrolled, and notes of its own. */
const placeOf = (number) => places.get(number) || places.set(number, { scroll: 0, notes: {} }).get(number)
/** Notes how far the page is scrolled, before leaving it. */
const notePlace = () => (placeOf(entry).scroll = scrollY)
/** The number of a new history entry. Based on the clock, so entries from before a reload aren't mistaken for it. */
const newEntry = () => ({ entry: (lastEntry = Math.max(lastEntry + 1, Date.now())) })

/**
 * Starts the router and opens the page in the address bar.
 * @param {Array<{pattern: RegExp, page: Function, need?: 'user'|'admin', name?: string}>} table
 * @param {object} options
 * @param {Function} options.allow  Called with a route. Returns a different page function to show instead, or nothing.
 * @param {Function} options.onChange Called before each page is drawn, to refresh the menus.
 * @param {Function} options.onError Called with (error, root) when a page can't open.
 */
export function startRouter(table, options) {
  routes = table
  hooks = options
  history.scrollRestoration = 'manual' // the browser would scroll before the page is drawn
  if (!history.state?.entry) history.replaceState(newEntry(), '')
  entry = history.state.entry
  addEventListener('popstate', () => {
    // The browser has already moved. If the person wants to stay, put the address back.
    if (!mayLeave()) return history.pushState({ entry }, '', currentAddress)
    notePlace()
    if (!history.state?.entry) history.replaceState(newEntry(), '')
    entry = history.state.entry
    open({ scroll: placeOf(entry).scroll })
  })
  addEventListener('beforeunload', (event) => {
    if (hasUnsavedChanges?.()) event.preventDefault()
  })
  document.addEventListener('click', followLink)
  return open()
}

/** Opens a page. Asks first if a form has unsaved changes. */
export function go(address, { replace = false } = {}) {
  if (!mayLeave()) return
  notePlace()
  history[replace ? 'replaceState' : 'pushState'](newEntry(), '', address)
  entry = history.state.entry
  open()
}

/** Draws the current page again, keeping the scroll position. Used after something on it changed. */
export const reload = () => open({ redraw: true })

/**
 * Asks before leaving a form.
 * @param {() => boolean} isDirty Tells whether there is anything to lose.
 * @returns {() => void} Call it once the form is saved.
 */
export function guardLeaving(isDirty) {
  hasUnsavedChanges = isDirty
  return () => {
    hasUnsavedChanges = null
  }
}

/** Whether the page can be left: nothing is unsaved, or the answer was yes. */
const mayLeave = () => !hasUnsavedChanges?.() || confirm('Leave without saving your changes?')

/** Opens links to our own pages without a full page load. Everything else is left to the browser. */
function followLink(event) {
  const link = event.target.closest?.('a[href^="/"]')
  const wantsNewTab = event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey
  if (!link || event.defaultPrevented || wantsNewTab || link.target || link.hasAttribute('download')) return
  event.preventDefault()
  go(link.getAttribute('href'))
}

/**
 * Draws the page for the address in the address bar.
 * @param {{redraw?: boolean, scroll?: number}} [options] `redraw` keeps the place on the page. `scroll` is where to
 *   go when returning to a page.
 */
async function open({ redraw = false, scroll = 0 } = {}) {
  const mine = ++visit
  const isOpen = () => mine === visit
  hasUnsavedChanges = null
  leavePage?.()
  leavePage = null
  for (const dialog of document.querySelectorAll('dialog[open]')) dialog.close()

  currentAddress = location.pathname + location.search
  const path = location.pathname.replace(/(.)\/$/, '$1') // "/import/" means "/import"
  const params = Object.assign(new URLSearchParams(location.search), { isOpen, place: placeOf(entry).notes })
  const route = routes.find(({ pattern }) => pattern.test(path))
  const instead = hooks.allow(route)
  hooks.onChange(route, { redraw })

  // Only show the loading line if the page takes long enough to notice.
  const slow = setTimeout(() => document.body.classList.add('loading'), 180)
  const root = h('div.page')
  try {
    if (instead) leavePage = await instead(root, params)
    else if (!route) throw new Error("There's no page at this address.")
    else {
      const cleanup = await route.page(root, params, ...path.match(route.pattern).slice(1))
      if (!isOpen()) return cleanup?.()
      leavePage = cleanup
    }
  } catch (error) {
    if (!isOpen()) return
    hooks.onError(error, root)
  } finally {
    clearTimeout(slow)
    if (isOpen()) document.body.classList.remove('loading')
  }
  if (!isOpen()) return

  const position = redraw ? scrollY : scroll
  const typingIn = redraw && main.contains(document.activeElement) ? document.activeElement : null
  fill(main, root)
  if (typingIn) keepFocus(typingIn, root)
  scrollTo(0, position)
  if (!redraw) main.focus({ preventScroll: true }) // so keyboards and screen readers start at the new page
}

/** After drawing a page again: puts the cursor back in the text box somebody was typing in, at the same place. */
function keepFocus(before, root) {
  const nameOf = (box) => box.name || box.getAttribute('aria-label')
  const same = [...root.querySelectorAll('input, textarea')].filter(
    (box) => nameOf(box) && nameOf(box) === nameOf(before),
  )
  if (same.length !== 1) return
  same[0].focus({ preventScroll: true })
  if (typeof before.selectionStart === 'number' && typeof same[0].selectionStart === 'number')
    same[0].setSelectionRange(before.selectionStart, before.selectionEnd)
}
