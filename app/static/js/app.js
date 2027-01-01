/**
 * Starts the interface: loads the session, draws the menus and connects addresses to pages.
 * See docs/ARCHITECTURE.md for how the files fit together.
 */
import { loadSession, saved, state, useSession } from './api.js'
import { fill, h, icon } from './dom.js'
import browsePage from './pages/browse.js'
import calendarPage from './pages/calendar.js'
import collectionsPage, { collectionPage, sharedCollectionPage } from './pages/collections.js'
import cookPage from './pages/cook.js'
import duplicatesPage from './pages/duplicates.js'
import { editRecipePage, newRecipePage } from './pages/edit.js'
import householdsPage, { householdSwitch } from './pages/households.js'
import importPage from './pages/import.js'
import recipePage from './pages/recipe.js'
import gapsPage from './pages/gaps.js'
import toolsPage from './pages/tools.js'
import peoplePage from './pages/people.js'
import aboutPage from './pages/about.js'
import backupPage from './pages/backup.js'
import databasesPage from './pages/databases.js'
import { foodFactsPage, substitutesPage } from './pages/foods.js'
import yourSettingsPage, { namesPage, siteSettingsPage } from './pages/settings.js'
import listsPage, { listPage, pantryPage } from './pages/shopping.js'
import { linkPage, setUpPage, signInPage } from './pages/signin.js'
import { reload, startRouter } from './router.js'
import { restoreTimers } from './timers.js'
import { toast } from './widgets.js'

/**
 * Every page. `need` is who may open it; nothing means visitors can too, if the site lets them read.
 * `open` pages work even on a site that is closed to visitors. This only decides what to show:
 * the server checks every request again by itself.
 */
const ROUTES = [
  { pattern: /^\/$/, page: browsePage },
  { pattern: /^\/recipe\/(\d+)$/, page: recipePage },
  { pattern: /^\/recipe\/(\d+)\/cook$/, page: cookPage },
  { pattern: /^\/recipe\/(\d+)\/edit$/, page: editRecipePage, need: 'user' },
  { pattern: /^\/new$/, page: newRecipePage, need: 'user' },
  { pattern: /^\/import$/, page: importPage, need: 'user' },
  { pattern: /^\/shared\/([\w-]+)$/, page: (root, params, token) => recipePage(root, params, null, token), open: true },
  {
    pattern: /^\/shared\/([\w-]+)\/cook$/,
    page: (root, params, token) => cookPage(root, params, null, token),
    open: true,
  },
  { pattern: /^\/shared\/c\/([\w-]+)$/, page: sharedCollectionPage, open: true },
  {
    pattern: /^\/shared\/(c\/[\w-]+\/\d+)$/,
    page: (root, params, token) => recipePage(root, params, null, token),
    open: true,
  },
  {
    pattern: /^\/shared\/(c\/[\w-]+\/\d+)\/cook$/,
    page: (root, params, token) => cookPage(root, params, null, token),
    open: true,
  },
  { pattern: /^\/calendar$/, page: calendarPage, need: 'user' },
  { pattern: /^\/shopping$/, page: listsPage, need: 'user' },
  { pattern: /^\/shopping\/(\d+)$/, page: listPage, need: 'user' },
  { pattern: /^\/duplicates$/, page: duplicatesPage, need: 'user' },
  { pattern: /^\/pantry$/, page: pantryPage, need: 'user' },
  { pattern: /^\/collections$/, page: collectionsPage },
  { pattern: /^\/collections\/(\d+)$/, page: collectionPage },
  { pattern: /^\/settings$/, page: yourSettingsPage, need: 'user' },
  { pattern: /^\/settings\/households$/, page: householdsPage, need: 'user' },
  { pattern: /^\/settings\/site$/, page: siteSettingsPage, need: 'admin' },
  { pattern: /^\/settings\/people$/, page: peoplePage, need: 'admin' },
  { pattern: /^\/settings\/names$/, page: namesPage, need: 'admin' },
  { pattern: /^\/settings\/nutrition$/, page: foodFactsPage, need: 'admin' },
  { pattern: /^\/settings\/substitutes$/, page: substitutesPage, need: 'admin' },
  { pattern: /^\/settings\/databases$/, page: databasesPage, need: 'admin' },
  { pattern: /^\/settings\/tools$/, page: toolsPage, need: 'admin' },
  { pattern: /^\/settings\/tools\/why\/(\w+)$/, page: gapsPage, need: 'admin' },
  { pattern: /^\/settings\/backup$/, page: backupPage, need: 'admin' },
  { pattern: /^\/settings\/about$/, page: aboutPage, need: 'user' },
  { pattern: /^\/login$/, page: signInPage, open: true },
  { pattern: /^\/(?:join|reset)\/([\w-]+)$/, page: linkPage, open: true },
]

/** Decides whether something else has to be shown first, such as signing in. */
function allow(route) {
  if (state.site.needs_setup) return setUpPage
  if (!route || state.user || route.open) return null
  return route.need || !state.site.public_browsing ? signInPage : null
}

/* ------------------------------------------------------------------- menus */

const MEMBER_LINKS = [
  ['/', 'Recipes', 'recipes'],
  ['/calendar', 'Calendar', 'calendar'],
  ['/shopping', 'Shopping', 'basket'],
  ['/collections', 'Collections', 'book'],
]
const VISITOR_LINKS = [
  ['/', 'Recipes', 'recipes'],
  ['/collections', 'Collections', 'book'],
]

/** The recipe list is also "current" while reading a recipe. Shopping also covers the pantry. */
function isCurrent(address) {
  const path = location.pathname
  if (address === '/') return path === '/' || path.startsWith('/recipe/')
  if (address === '/shopping') return path.startsWith('/shopping') || path === '/pantry'
  return path.startsWith(address)
}

/** Draws the side menu (wide screens), the top bar and the bottom tabs (phones). CSS shows the right ones. */
function drawMenus() {
  const { user, site } = state
  const closed = site.needs_setup || (!user && !site.public_browsing)
  const links = closed ? [] : user ? MEMBER_LINKS : VISITOR_LINKS
  const link = ([href, label, name]) =>
    h('a', { href, 'aria-current': isCurrent(href) && 'page' }, icon(name), h('span', label))
  const add = () =>
    h(
      'a.add',
      { href: '/import', 'aria-current': isCurrent('/import') && 'page' },
      icon('plus'),
      h('span', 'Add recipe'),
    )
  const account = user
    ? h(
        'a.account',
        { href: '/settings', 'aria-label': 'Settings', 'aria-current': isCurrent('/settings') && 'page' },
        h('span.initial', user.name[0].toUpperCase()),
        h('span', user.name),
      )
    : site.needs_setup
      ? null
      : h('a.account', { href: '/login' }, icon('user'), h('span', 'Sign in'))
  const brand = () =>
    h('a.brand', { href: '/', 'aria-label': site.site_name }, icon('ladle'), h('span', site.site_name))

  document.body.classList.toggle('no-menu', !links.length)
  fill(
    document.getElementById('side'),
    brand(),
    user && add(),
    h('nav', { 'aria-label': 'Main' }, links.map(link)),
    householdSwitch('quiet household'),
    account,
  )
  fill(document.getElementById('top'), brand(), householdSwitch('quiet household'), account?.cloneNode(true))
  const half = Math.ceil(links.length / 2)
  fill(
    document.getElementById('tabs'),
    links.slice(0, half).map(link),
    user && links.length > 0 && add(),
    links.slice(half).map(link),
  )
}

/* ------------------------------------------------------------------ router */

/** Before each page: the menus show where you are, and a page that sets no title of its own gets the site's. */
function onChange(route, { redraw }) {
  drawMenus()
  if (!redraw) document.title = state.site.site_name
}

/** Shows why a page didn't open. If the sign-in has run out, asks to sign in again instead. */
function onError(error, root) {
  if (error.status === 401 && state.user) {
    state.user = null
    drawMenus()
    signInPage(root)
    return
  }
  fill(
    root,
    h(
      'div.empty',
      h('h2', error.offline ? "You're offline" : 'This page couldn’t open'),
      h('p', error.message),
      h(
        'div.row',
        h('button.btn', { type: 'button', onclick: reload }, 'Try again'),
        h('a.btn', { href: '/' }, 'All recipes'),
      ),
    ),
  )
}

/* ------------------------------------------------------------------- start */

try {
  await loadSession()
} catch (error) {
  // No connection: open with what is known from last time, so saved recipes and lists still work.
  const last = error.offline && saved.get('session', null)
  if (last) useSession(last)
  else toast(error.message)
}
restoreTimers()
startRouter(ROUTES, { allow, onChange, onError })

// Only available over https or on localhost. Without it the site works, but not offline.
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {})
