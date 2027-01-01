/** The small window under the extension's button: save this page, or let the browser work through the waiting links. */
/* global chrome, LADLE */
const find = (id) => document.getElementById(id)
const result = find('result')

/** Asks background.js to do something. Throws an Error with the reason if it couldn't. */
async function tell(message) {
  const answer = await chrome.runtime.sendMessage(message)
  if (answer?.error) throw new Error(answer.error)
  return answer?.result
}

/** Shows a line of text, with other elements behind it. */
function show(text, ...more) {
  result.hidden = false
  result.replaceChildren(text, ...more)
}

/** A link to a recipe on the site. */
function link(id, text) {
  const a = document.createElement('a')
  a.href = `${LADLE.address}/recipe/${id}`
  a.target = '_blank'
  a.textContent = text
  return a
}

/** Says what became of the page that was sent. */
function tellResult({ state, note, title, recipe_id: id }) {
  const again = document.createElement('button')
  again.className = 'link'
  again.textContent = 'Save it anyway'
  again.onclick = () => save(true)
  if (state === 'added') return show('Saved: ', link(id, title))
  if (state === 'duplicate') return show('You already have this one: ', link(id, title))
  if (state === 'similar') return show('This looks like one you have: ', link(id, note), '. ', again)
  if (state === 'incomplete') return show(`${note} `, again)
  show(note)
}

/** Sends the open page to Ladle. `anyway` saves it although the same recipe is there already. */
async function save(anyway = false) {
  find('save').disabled = true
  show('Reading the page…')
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true })
    tellResult(await tell({ do: 'save', tab: tab.id, anyway }))
  } catch (error) {
    show(error.message)
  }
  find('save').disabled = false
}

/** Draws the part about the waiting links. */
async function drawList() {
  const { work } = await chrome.storage.session.get('work')
  const waiting = await tell({ do: 'waiting' }).catch((error) => (show(error.message), { count: 0 }))
  const on = work?.on
  find('list').hidden = !waiting.count && !on
  find('count').textContent = on
    ? work.asks
      ? 'A site wants to see that you are there. Do what it asks in the tab that opened.'
      : `Working: ${work.done} done, ${work.added} added, ${work.left ?? waiting.count} to go`
    : `${waiting.count} ${waiting.count === 1 ? 'link needs' : 'links need'} your browser`
  find('work').textContent = on ? 'Stop' : 'Open them for me'
  find('work').dataset.on = on ? '1' : ''
  if (work?.problem) show(work.problem)
}

find('site').textContent = LADLE.name
find('save').onclick = () => save()
find('work').onclick = async () => {
  if (find('work').dataset.on) return tell({ do: 'stop' }).then(drawList)
  // The browser asks the person whether the extension may read the pages it opens.
  if (await chrome.permissions.request({ origins: ['*://*/*'] })) await tell({ do: 'start' })
  drawList()
}
find('by-itself').onchange = async (event) => {
  const allowed = event.target.checked && (await chrome.permissions.request({ origins: ['*://*/*'] }))
  event.target.checked = allowed
  await chrome.storage.local.set({ byItself: allowed })
}
chrome.storage.local.get('byItself').then(({ byItself }) => (find('by-itself').checked = !!byItself))
chrome.storage.session.onChanged.addListener(drawList)
drawList()
