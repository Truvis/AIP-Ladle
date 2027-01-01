/**
 * The part of the extension that does the work. It talks to one site only: yours, with the key in settings.js.
 *
 * save(tab)     sends the page in a tab and tells what became of it
 * workList()    opens the links that the site couldn't open itself, one after another in background tabs
 *
 * What is going on is kept in chrome.storage.session under "work", because the browser may stop and restart this script
 * at any time. The popup draws what is there.
 */
/* global chrome, importScripts, LADLE */
if (typeof LADLE === 'undefined' && typeof importScripts === 'function') importScripts('settings.js')

const TAB_SECONDS = 30 // to load a page and find a recipe in it
const PERSON_SECONDS = 180 // when the page first wants to see that somebody is there
const BETWEEN = 1500 // milliseconds between two pages
/** Waits this many milliseconds. */
const pause = (time) => new Promise((resolve) => setTimeout(resolve, time))

/** Asks the site something. Returns its answer, or throws an Error with the reason in words. */
async function ask(path, body) {
  let answer
  try {
    answer = await fetch(LADLE.address + path, {
      method: body ? 'POST' : 'GET',
      headers: { Authorization: `Bearer ${LADLE.key}`, 'X-Ladle': '1', 'Content-Type': 'application/json' },
      credentials: 'omit',
      ...(body && { body: JSON.stringify(body) }),
    })
  } catch {
    throw new Error(`${LADLE.name} can’t be reached at ${LADLE.address}.`)
  }
  const data = await answer.json().catch(() => ({}))
  if (answer.status === 401) throw new Error(`${LADLE.name} doesn’t know this extension any more. Download it again.`)
  if (!answer.ok) throw new Error(data.error || `${LADLE.name} answered with an error.`)
  return data
}

/** Runs inside a page: how far it is, and its source. */
function lookAtPage() {
  const data = [...document.querySelectorAll('script[type*="ld+json"]')].some((one) => /"Recipe"/.test(one.textContent))
  const text = document.body ? document.body.innerText : ''
  return {
    ready: document.readyState === 'complete',
    recipe: data || !!document.querySelector('[itemtype*="schema.org/Recipe"], .wprm-recipe, .tasty-recipes'),
    words: /ingredients/i.test(text),
    asks:
      /just a moment|attention required|are you (a )?(robot|human)|verify(ing)? (that )?you|security check|one more step/i.test(
        document.title,
      ) || !!document.querySelector('#challenge-form, #challenge-running, #px-captcha, #sec-if-cpt-container'),
    size: text.length,
    url: location.href,
    html: document.documentElement.outerHTML,
  }
}

/** Looks at the page in a tab. Null while there is nothing to look at yet, or for pages the browser keeps to itself. */
async function look(tabId) {
  try {
    const [found] = await chrome.scripting.executeScript({ target: { tabId }, func: lookAtPage })
    return found?.result || null
  } catch {
    return null
  }
}

/** The bytes of a picture as base64, fetched with this browser's own cookies. */
async function picture(address) {
  const answer = await fetch(address)
  if (!answer.ok || !(answer.headers.get('content-type') || '').startsWith('image/')) return null
  const bytes = new Uint8Array(await answer.arrayBuffer())
  let text = ''
  for (let i = 0; i < bytes.length; i += 32768) text += String.fromCharCode(...bytes.subarray(i, i + 32768))
  return btoa(text)
}

/** Sends a page, and afterwards the picture if the recipe's site refused to give it to yours. */
async function send(page, more = {}) {
  const result = await ask('/api/companion/page', { url: page.url, html: page.html, ...more })
  for (const address of result.pictures || []) {
    const data = await picture(address).catch(() => null)
    if (!data) continue
    await ask('/api/companion/picture', { recipe_id: result.recipe_id, data }).catch(() => null)
    break
  }
  return result
}

/** Saves the recipe in a tab. "anyway" saves it even when it looks like one that is there. */
async function save(tabId, anyway) {
  const page = await look(tabId)
  if (!page) throw new Error('This page can’t be read. Try it on the page of a recipe.')
  return send(page, { anyway })
}

/* ------------------------------------------------------------- the list */

/** What is being worked on, or null. It is kept in the browser, because this script is stopped whenever it has nothing to do. */
const work = () => chrome.storage.session.get('work').then((found) => found.work || null)
/** Writes down how far the work is, for the small window to show. */
const note = async (change) => chrome.storage.session.set({ work: { ...(await work()), ...change } })
let running = false

/** Opens one link in a background tab and waits for its recipe. Returns what became of it. */
async function openAndSend(item) {
  const tab = await chrome.tabs.create({ url: item.url, active: false })
  try {
    let limit = Date.now() + TAB_SECONDS * 1000
    let asked = false
    let page = null
    let same = 0
    while (Date.now() < limit) {
      await pause(700)
      if (!(await work())?.on) return null // stopped
      const now = await look(tab.id)
      if (!now) continue
      if (now.asks) {
        if (!asked) {
          // Only a person may do this. The tab comes forward once, and goes on by itself afterwards.
          asked = true
          limit = Date.now() + PERSON_SECONDS * 1000
          await chrome.tabs.update(tab.id, { active: true })
          await note({ asks: item.url })
        }
        continue
      }
      if (asked) await note({ asks: null })
      if (asked) limit = Math.min(limit, Date.now() + TAB_SECONDS * 1000)
      asked = false
      same = page && page.size === now.size ? same + 1 : 0
      page = now
      if (now.recipe && now.ready) break
      if (now.ready && now.words && same > 3) break // no recipe data, but nothing more is coming either
    }
    await note({ asks: null })
    if (!page) return { state: 'failed', note: 'The page didn’t open.' }
    return await send(page, { id: item.id })
  } catch (error) {
    return { state: 'failed', note: error.message }
  } finally {
    chrome.tabs.remove(tab.id).catch(() => {}) // it may have been closed already
  }
}

/** Works through the links that need this browser. */
async function workList() {
  if (running) return
  running = true
  await note({ on: true, done: 0, added: 0, problem: '', asks: null })
  try {
    const seen = new Set() // so that one that fails isn't opened again and again
    for (;;) {
      const { items } = await ask('/api/companion/waiting')
      const next = items.filter((item) => !seen.has(item.id))
      if (!next.length) break
      await note({ left: next.length })
      for (const item of next) {
        seen.add(item.id)
        if (!(await work())?.on) return
        const result = await openAndSend(item)
        const now = await work()
        if (result) {
          await note({ done: now.done + 1, left: now.left - 1, added: now.added + (result.state === 'added' ? 1 : 0) })
        }
        await pause(BETWEEN)
      }
    }
  } catch (error) {
    await note({ problem: error.message })
  } finally {
    running = false
    await note({ on: false, asks: null })
    await showCount()
  }
}

/** Puts the number of waiting links on the button, and starts by itself if the person wants that. */
async function showCount() {
  try {
    const { count } = await ask('/api/companion/waiting')
    await chrome.action.setBadgeText({ text: count ? String(count) : '' })
    const { byItself } = await chrome.storage.local.get('byItself')
    const may = await chrome.permissions.contains({ origins: ['*://*/*'] })
    if (count && byItself && may && !running) workList()
  } catch {
    await chrome.action.setBadgeText({ text: '' }) // away from home, most likely
  }
}

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  const jobs = {
    save: () => save(message.tab, message.anyway),
    waiting: () => ask('/api/companion/waiting'),
    start: async () => (workList(), {}),
    stop: async () => (await note({ on: false }), {}),
  }
  jobs[message.do]?.().then(
    (result) => reply({ result }),
    (error) => reply({ error: error.message }),
  )
  return true // the answer comes later
})
chrome.alarms.onAlarm.addListener(showCount)
chrome.alarms.create('look', { periodInMinutes: 2, delayInMinutes: 0.1 })
