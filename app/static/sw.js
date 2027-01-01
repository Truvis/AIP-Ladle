/**
 * Service worker: keeps the interface and recently opened pages on the device, so they open without a connection.
 *
 * The network comes first for the page itself and for everything in it, so nobody is stuck with something old. The saved copy is
 * only used when the network fails. Pictures and the files of the interface are the exception: what is at their address never
 * changes, so the copy is used straight away.
 *
 * __VERSION__ and __FILES__ are filled in by the server (see service_worker() in app/main.py).
 */
const SHELL = 'shell-__VERSION__' // the interface itself
const DATA = 'data-2' // recipes, lists and pictures the person has opened
const FILES = __FILES__ // a list of addresses
const MOST_ENTRIES = 400

/** Never kept: large or secret answers, and shopping lists, which look after themselves (see pages/shopping.js). */
const SKIP = /^\/(api\/(backup|export|settings|users|names|lists\/)|calendar\/)/

self.addEventListener('install', (event) => {
  const download = caches.open(SHELL).then((cache) => cache.addAll(FILES))
  event.waitUntil(download.then(() => self.skipWaiting()))
})

self.addEventListener('activate', (event) => {
  const removeOld = async () => {
    const names = await caches.keys()
    await Promise.all(names.filter((name) => name !== SHELL && name !== DATA).map((name) => caches.delete(name)))
    await self.clients.claim()
  }
  event.waitUntil(removeOld())
})

/** Sent when someone signs out: forget everything they opened. */
self.addEventListener('message', (event) => {
  if (event.data === 'forget') event.waitUntil(caches.delete(DATA))
})

/** Saves a copy of a good answer, and drops the oldest ones when there are too many. */
async function keep(cacheName, request, response) {
  if (!response.ok) return response
  const copy = response.clone()
  const cache = await caches.open(cacheName)
  await cache.put(request, copy)
  if (cacheName === DATA) {
    const entries = await cache.keys()
    const extra = entries.slice(0, Math.max(0, entries.length - MOST_ENTRIES))
    await Promise.all(extra.map((entry) => cache.delete(entry)))
  }
  return response
}

/** Network first, then the saved copy, then the original error. */
async function networkFirst(cacheName, request) {
  try {
    return await keep(cacheName, request, await fetch(request))
  } catch (error) {
    const copy = await caches.match(request)
    if (copy) return copy
    throw error
  }
}

/** The saved copy if there is one, otherwise the network. For what never changes. */
async function savedFirst(cacheName, request) {
  return (await caches.match(request)) || keep(cacheName, request, await fetch(request))
}

/** Every page is the same HTML file, so the saved front page stands in for any address. */
const openPage = (request) => fetch(request).catch(() => caches.match('/'))

self.addEventListener('fetch', (event) => {
  const { request } = event
  const url = new URL(request.url)
  if (request.method !== 'GET' || url.origin !== location.origin || SKIP.test(url.pathname)) return
  if (url.pathname.startsWith('/img/')) event.respondWith(savedFirst(DATA, request))
  else if (FILES.includes(url.pathname) && url.pathname !== '/') event.respondWith(savedFirst(SHELL, request))
  else if (request.mode === 'navigate') event.respondWith(openPage(request))
  else event.respondWith(networkFirst(url.pathname.startsWith('/api/') ? DATA : SHELL, request))
})
