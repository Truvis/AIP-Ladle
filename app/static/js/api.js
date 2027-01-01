/**
 * Talking to the server, plus the few facts every page needs: who is signed in and how the site is set up.
 */

/**
 * Shared state, filled in by `loadSession()`.
 * @property {object|null} user   The signed-in person, or null for a visitor.
 * @property {object} site        Site name, whether visitors may read, whether AI is on, and so on.
 * @property {Map<number, object>} selected  Recipes ticked in the list, by id. Kept while moving between pages.
 */
export const state = { user: null, site: {}, selected: new Map() }

/** An error with a message that can be shown as it is. `offline` is true when the server couldn't be reached. */
export class ApiError extends Error {
  constructor(message, details = {}) {
    super(message)
    Object.assign(this, details)
  }
}

/**
 * Sends a request and returns the answer.
 *
 * @param {string} path For example "/api/recipes/3".
 * @param {string} [method]
 * @param {object|FormData} [body] An object is sent as JSON. FormData is used for files.
 * @returns {Promise<any>}
 * @throws {ApiError} With the server's explanation, its HTTP `status`, and any extra fields it sent.
 */
export async function api(path, method = 'GET', body) {
  // The server refuses changes without this header. Another website can't add it, so it can't act in your name.
  const options = { method, headers: { 'X-Ladle': '1' }, credentials: 'same-origin' }
  if (body instanceof FormData) {
    options.body = body
  } else if (method !== 'GET') {
    options.body = JSON.stringify(body ?? {})
    options.headers['Content-Type'] = 'application/json'
  }

  let response
  try {
    response = await fetch(path, options)
  } catch {
    throw new ApiError("Can't reach the server. Check your connection.", { offline: true })
  }
  const data = await response.json().catch(() => ({}))
  if (!response.ok) {
    const message = data.error || `The server answered with an error (${response.status}).`
    throw new ApiError(message, { ...data, status: response.status })
  }
  return data
}

/** Asks the server who is signed in, and remembers the answer so the app can still open offline. */
export async function loadSession() {
  const session = await api('/api/boot')
  const before = saved.get('session', null)?.user
  if (before && before.id !== session.user?.id) forgetPerson() // someone else, or the sign-in ran out
  useSession(session)
  saved.set('session', { ...session, feed: null }) // the calendar address is a secret, so it isn't kept
}

/** Removes what this browser kept for a person: lists, progress, timers and copies for offline use. */
export function forgetPerson() {
  navigator.serviceWorker?.controller?.postMessage('forget')
  saved.forgetPerson()
}

/** Applies a session, either fresh from the server or remembered from last time. */
export function useSession(session) {
  state.user = session.user
  state.site = session
  document.title = session.site_name
  if (session.user) for (const name of Object.keys(LOOK)) setLook(name, session.user.prefs[name] || LOOK[name])
}

/** How the site looks for somebody who never chose: the same as in theme.js and manage.py. */
export const LOOK = { theme: 'auto', pattern: 'herbs', strength: 'medium' }

/** Changes one of the things above. app.css does the rest. theme.js reads the saved value before the next page paints. */
export function setLook(name, value) {
  document.documentElement.dataset[name] = value
  try {
    localStorage.setItem(name, value)
  } catch {
    /* Storage can be switched off. The choice still applies until the page is closed. */
  }
}

/** Small things kept in this browser. Every call is safe when storage is full or switched off. */
export const saved = {
  /** Reads a value, or returns the fallback if it is missing or unreadable. */
  get(key, fallback) {
    try {
      return JSON.parse(localStorage.getItem(key)) ?? fallback
    } catch {
      return fallback
    }
  },
  /** Stores a value. */
  set(key, value) {
    try {
      localStorage.setItem(key, JSON.stringify(value))
    } catch {
      /* Nothing here is essential, so carry on without it. */
    }
  },
  /** Removes everything that belongs to a person. Used when signing out. */
  forgetPerson() {
    try {
      for (const key of Object.keys(localStorage)) {
        if (/^(list-|checks-|swaps-|session$|timers$)/.test(key)) localStorage.removeItem(key)
      }
    } catch {
      /* Nothing was stored. */
    }
  },
}

/**
 * The address of a recipe that was opened with a secret link.
 * @param {string} token That of the recipe, or "c/:token/:id" for one out of a collection.
 */
export const sharedAddress = (token) => {
  const [, collection, id] = token.match(/^c\/([\w-]+)\/(\d+)$/) || []
  return collection ? `/api/shared-collections/${collection}/recipes/${id}` : `/api/shared/${token}`
}
