/**
 * Bringing recipes in: from links, files of all kinds, pasted text, or a page sent by the bookmark button.
 *
 * One link or one photo is shown for checking before it is saved. Anything more is saved by the server in the background,
 * and this page shows what became of each (see app/batch.py).
 */
import { api, state } from '../api.js'
import { seenByChoices, seenByValues } from '../actions.js'
import { fill, h, icon } from '../dom.js'
import { plural, showDay, dayOf } from '../format.js'
import { checkbox, confirmAction, field, guard, segmented, select, toast } from '../widgets.js'
import { openRemote } from '../remote.js'
import { recipeForm } from './edit.js'

const SOURCES = [
  ['link', 'Links'],
  ['file', 'Photos and files'],
  ['text', 'Text'],
]

/** What to do when the browser container could have helped, but isn't there. */
const browserHelp = () =>
  h(
    'p.help',
    'Whoever runs this site can start it with “docker compose up -d”. It needs the “browser” part of docker-compose.yml. Settings → About shows whether it answers.',
  )

/* ------------------------------------------------- the person's own browser */

/**
 * The code behind the bookmark. It runs on the recipe site, in the person's own browser:
 * it opens our import page, waits for it to say it is ready, then sends the page's HTML across.
 * Both sides name the exact address they talk to, so no other site can listen in.
 */
function bookmarkCode() {
  const send = `(()=>{
    const home='${location.origin}', tab=window.open(home+'/import?from=browser');
    if(!tab){alert('Allow pop-ups for this site, then try again.');return}
    const reply=e=>{
      if(e.origin!==home||e.data!=='ladle-ready')return;
      tab.postMessage({ladle:1,url:location.href,html:document.documentElement.outerHTML},home);
      removeEventListener('message',reply)};
    addEventListener('message',reply)})()`
  return `javascript:${encodeURIComponent(send.replace(/\n\s*/g, ''))}`
}

/** Explains the bookmark button, for the import page and Settings. */
export function bookmarkHelp() {
  const code = bookmarkCode()
  const explain = (event) => {
    event.preventDefault()
    toast('Drag this to your bookmarks bar. Then press it while looking at a recipe.')
  }
  return h(
    'div.stack',
    h(
      'p',
      'This button sends the page you are looking at to this site, on any browser. Drag it to your bookmarks bar.',
    ),
    h('div', h('a.btn.bookmark', { href: code, onclick: explain }, icon('ladle'), `Save to ${state.site.site_name}`)),
    h(
      'details',
      h('summary', 'On a phone or tablet'),
      h(
        'p.help',
        'Bookmark any page, then edit the bookmark and replace its address with this text. Open it from your bookmarks while looking at a recipe.',
      ),
      h('textarea.short', {
        readonly: true,
        'aria-label': 'Bookmark address',
        value: code,
        onfocus: (event) => event.target.select(),
      }),
    ),
  )
}

/** The browser extension: what it does, how to add it, and the browsers that have it. For this page and Settings. */
export function extensionHelp() {
  const list = h('div')
  const draw = guard(async () => {
    const { companions } = await api('/api/companion')
    const row = (one) =>
      h(
        'div.line',
        h(
          'span.grow',
          `Made on ${showDay(dayOf(one.created_at))}`,
          h('span.help', one.last_used ? `Last used ${showDay(dayOf(one.last_used))}` : 'Not used yet'),
        ),
        h(
          'button.link',
          { type: 'button', onclick: guard(async () => (await api(`/api/companion/${one.id}`, 'DELETE'), draw())) },
          'Switch off',
        ),
      )
    fill(list, companions.map(row))
  })
  const make = guard(async () => {
    const answer = await fetch('/api/companion', {
      method: 'POST',
      headers: { 'X-Ladle': '1', 'Content-Type': 'application/json' },
      body: JSON.stringify({ address: location.origin }),
    })
    if (!answer.ok) throw new Error((await answer.json()).error)
    const link = h('a', { href: URL.createObjectURL(await answer.blob()), download: 'ladle-extension.zip' })
    link.click()
    setTimeout(() => URL.revokeObjectURL(link.href), 60_000)
    draw()
  })
  draw()
  return h(
    'div.stack',
    h(
      'p',
      'Some sites only open for a person. The extension opens them in your own browser, where you are signed in and known. It has a button that saves the recipe you are looking at, and it can work through all the links this site couldn’t open, in background tabs, and save them.',
    ),
    h('div', h('button.btn', { type: 'button', onclick: make }, icon('download'), 'Download the extension')),
    h(
      'details',
      h('summary', 'How to add it to Chrome, Edge, Brave or another Chromium browser'),
      h(
        'ol.numbered',
        h('li', 'Unpack the zip to a folder that can stay where it is.'),
        h('li', 'Open chrome://extensions and switch on “Developer mode”.'),
        h('li', 'Press “Load unpacked” and choose the folder “ladle-extension”.'),
        h('li', 'Pin it, so its button is always in view. It shows how many links are waiting.'),
      ),
      h('p.help', 'It holds a key to your account, so don’t pass the file on. Each download gets a key of its own.'),
    ),
    list,
  )
}

/* ------------------------------------------------------------ many at once */

/** The groups in which the items are shown: name, title, and which items belong to it. Added ones go last. */
const GROUPS = [
  [
    'yours',
    'Need you to open them',
    (item) => item.state === 'failed' && ['blocked', 'no_browser'].includes(item.code),
  ],
  ['similar', 'Possible duplicates', (item) => item.state === 'similar'],
  ['incomplete', 'Not a whole recipe', (item) => item.state === 'incomplete'],
  ['failed', 'Couldn’t be read', (item) => item.state === 'failed'],
  ['check', 'Added, please check', (item) => item.state === 'added' && item.note],
  ['reading', 'Reading now', (item) => item.state === 'reading'],
  ['waiting', 'Waiting', (item) => item.state === 'waiting'],
  ['opened', 'Opened', (item) => item.state === 'opened'],
  ['duplicate', 'Already here', (item) => item.state === 'duplicate'],
  ['added', 'Added', (item) => item.state === 'added'],
]
const NEED_A_LOOK = ['yours', 'similar', 'incomplete', 'failed', 'check']
const RETRY = '/api/import/batch/retry'
const LOOK_AGAIN = 1500 // milliseconds between looking how far it is
const MOST_ROWS = 200 // of one group. More would be slow to draw.

/**
 * Shows what is being added in the background, and keeps the list up to date until all is done.
 * @param {HTMLElement} place Where to draw it.
 * @param {object} params The page's params, to stop when the person leaves.
 * @param {Function} addMore Called when the person wants to add others.
 * @param {(item: object) => void} lookAt Called to open one item for checking.
 */
async function followBatch(place, params, addMore, lookAt) {
  const view = h('section.stack.batch')
  const act = (path, method, body) =>
    guard(async () => {
      await api(path, method, body)
      busy = draw(await load())
    })
  const load = () => api('/api/import/batch')
  let howMany = 0 // things on the list
  const open = new Map() // group -> whether the person opened or closed it, so redrawing doesn't change that

  /** Empties the list. Asks first when there are things in it that haven't become recipes. */
  const clearList = (open) =>
    guard(async () => {
      const text = `${plural(open, 'item')} on it ${open === 1 ? 'isn’t' : 'aren’t'} in your recipes. What was added stays.`
      if (open && !(await confirmAction('Clear the list?', text, 'Clear'))) return
      await api('/api/import/batch', 'DELETE')
      addMore()
    })

  /** Saves a page that was opened here as the recipe of an item on the list. */
  const saveFrom = (item, page) => api('/api/companion/page', 'POST', { id: item.id, url: page.url, html: page.html })
  const siteOf = (item) => {
    try {
      return new URL(item.url).hostname
    } catch {
      return item.url
    }
  }
  /**
   * Opens one page of every site that refuses, one after another, for a person to answer. Once a site knows the person, the
   * server can usually read its other pages like any other, so those are tried again by themselves.
   */
  const openAll = (items) =>
    guard(async () => {
      const sites = new Map()
      for (const item of items) sites.set(siteOf(item), [...(sites.get(siteOf(item)) || []), item])
      let number = 0
      for (const [site, [first, ...others]] of sites) {
        const title = sites.size > 1 ? `${++number} of ${sites.size}: ${site}` : site
        const page = await openRemote(first.url, { title, canSkip: sites.size > 1 }).catch((error) => {
          toast(`${site}: ${error.message}`)
          return 'skip'
        })
        if (!page) break
        if (page === 'skip') continue
        const { state: became, note } = await saveFrom(first, page)
        if (became === 'failed') toast(`${site}: ${note}`)
        else if (others.length) await api(RETRY, 'POST', { ids: others.map((item) => item.id) })
        busy = draw(await load())
      }
      busy = draw(await load())
    })

  /** One item, with what can be done about it. */
  const row = (group) => (item) => {
    const again = (label, anyway) =>
      h(
        'button.link',
        { type: 'button', onclick: act('/api/import/batch/retry', 'POST', { ids: [item.id], anyway }) },
        label,
      )
    const name = item.title || item.url
    return h(
      'div.line',
      h(
        'span.grow.wrap',
        item.recipe_id && item.state !== 'similar' ? h('a', { href: `/recipe/${item.recipe_id}` }, name) : name,
        item.state === 'similar' &&
          h('span.help', 'You have ', h('a', { href: `/recipe/${item.recipe_id}` }, item.note), '.'),
        item.state !== 'similar' && item.note && h('span.help', item.note),
        item.title && item.title !== item.url && item.state !== 'added' && h('span.help', item.url),
      ),
      group === 'yours' &&
        state.site.browser &&
        h(
          'button.link',
          {
            type: 'button',
            onclick: guard(async () => {
              const page = await openRemote(item.url)
              if (!page) return
              await saveFrom(item, page)
              busy = draw(await load())
            }),
          },
          'Open in Ladle',
        ),
      group === 'yours' && h('a', { href: item.url, target: '_blank', rel: 'noopener noreferrer' }, 'Open in a tab'),
      ['similar', 'incomplete'].includes(item.state) && again('Save anyway', true),
      item.state === 'incomplete' && h('button.link', { type: 'button', onclick: () => lookAt(item) }, 'Check it'),
      item.state === 'failed' && again('Try again', false),
    )
  }

  /** Draws the list, and tells whether there is more to come. */
  function draw({ items, counts, busy }) {
    howMany = items.length
    const left = [...items]
    const groups = GROUPS.map(([name, label, belongs]) => {
      const rows = left.filter(belongs)
      for (const item of rows) left.splice(left.indexOf(item), 1)
      return { name, label, rows }
    })
    const done = items.length - (counts.waiting || 0) - (counts.reading || 0)
    const recipes = items.length - (counts.opened || 0)
    const idsOf = (...names) =>
      groups.filter((group) => names.includes(group.name)).flatMap((group) => group.rows.map((item) => item.id))
    const drawGroup = ({ name, label, rows }) => {
      if (!rows.length) return null
      const box = h(
        'details',
        {
          open: open.get(name) ?? NEED_A_LOOK.includes(name),
          ontoggle: () => open.set(name, box.open),
        },
        h('summary', `${label} (${rows.length.toLocaleString()})`),
        name === 'yours' &&
          h(
            'div.stack.your-browser',
            h(
              'p',
              state.site.browser
                ? 'These sites want to see a person first. Open them in Ladle, one after another, and answer what each asks. The recipe is added, and the other links of that site are tried again.'
                : 'These sites turn away servers, but open for you.',
            ),
            state.site.browser &&
              h('div', h('button.btn.main', { type: 'button', onclick: openAll(rows) }, 'Open them in Ladle')),
            !state.site.browser && browserHelp(),
            h(
              'details',
              h('summary', state.site.browser ? 'If a site refuses even then: the extension' : 'Get the extension'),
              extensionHelp(),
            ),
          ),
        h('div', rows.slice(0, MOST_ROWS).map(row(name))),
        rows.length > MOST_ROWS && h('p.help', `And ${(rows.length - MOST_ROWS).toLocaleString()} more.`),
      )
      return box
    }
    const bar = h('div.progress', h('i'))
    bar.firstChild.style.width = `${(100 * done) / (items.length || 1)}%`
    const failed = idsOf('failed', 'yours')
    const doubtful = idsOf('similar', 'incomplete')
    // Someone reading the extension's instructions keeps them open while the list goes on.
    if (busy && view.querySelector('.your-browser details[open]')) return busy
    fill(
      view,
      h(
        'div',
        { role: 'status' },
        h(
          'h2',
          busy
            ? `${done.toLocaleString()} of ${items.length.toLocaleString()} done`
            : `Finished: ${(counts.added || 0).toLocaleString()} of ${recipes.toLocaleString()} added`,
        ),
      ),
      bar,
      busy && h('p.soft', 'This goes on by itself. You can leave this page and come back.'),
      groups.map(drawGroup),
      h(
        'div.row',
        !busy && h('button.btn.main', { type: 'button', onclick: addMore }, 'Add more'),
        failed.length > 1 &&
          h(
            'button.btn',
            { type: 'button', onclick: act('/api/import/batch/retry', 'POST', { ids: failed }) },
            'Try all failed ones again',
          ),
        doubtful.length > 1 &&
          h(
            'button.btn',
            { type: 'button', onclick: act('/api/import/batch/retry', 'POST', { ids: doubtful, anyway: true }) },
            `Save all ${doubtful.length} doubtful ones anyway`,
          ),
        h(
          'button.btn',
          { type: 'button', onclick: clearList(doubtful.length + failed.length) },
          busy ? 'Stop' : 'Clear this list',
        ),
      ),
    )
    return busy
  }

  let busy = draw(await load())
  fill(place, view)
  let rounds = 0
  const look = async () => {
    if (!params.isOpen() || !place.contains(view)) return // something else is shown now
    // When nothing is going on here, the extension may still be adding things.
    if (busy || ++rounds % 6 === 0) busy = await load().then(draw, () => true) // no connection: look again later
    setTimeout(look, LOOK_AGAIN + howMany) // a list of thousands is work to send, and it needn't be to the second
  }
  setTimeout(look, LOOK_AGAIN + howMany)
}

/** Sends one file as it is, and tells how far it is. Resolves to the server's answer. */
export function sendFile(file, options, onprogress, address = '/api/import/upload') {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest() // fetch() can't tell how much has been sent
    request.open('POST', `${address}?${new URLSearchParams({ name: file.name, ...options })}`)
    request.setRequestHeader('X-Ladle', '1')
    request.upload.onprogress = (event) => onprogress(event.loaded)
    request.onerror = () => reject(new Error(`${file.name} couldn’t be sent. Check the connection.`))
    request.onload = () => {
      let answer = {}
      try {
        answer = JSON.parse(request.responseText)
      } catch {
        /* a proxy in front of the site answers in its own way */
      }
      if (request.status < 300) resolve(answer)
      else if (request.status === 413)
        reject(new Error(answer.error || `${file.name} is larger than the server takes.`))
      else reject(new Error(answer.error || `${file.name} couldn’t be sent (${request.status}).`))
    }
    request.send(file)
  })
}

const LARGEST_PHOTO = 3200 // pixels on the longest side. More doesn't make the letters clearer, only the upload slower.

/**
 * A photo the way the server can read it. The ones an iPhone keeps (HEIC) can only be opened by the phone itself, so they are
 * turned into a JPG here. So are very large ones, to make them smaller. When that doesn't work, it is sent as it is.
 */
async function readyPhoto(file) {
  const isHeic = /hei[cf]/i.test(file.type) || /\.hei[cf]$/i.test(file.name)
  if (!isHeic && file.size < 5_000_000) return file
  try {
    const picture = await createImageBitmap(file, { imageOrientation: 'from-image' })
    const factor = Math.min(1, LARGEST_PHOTO / Math.max(picture.width, picture.height))
    const canvas = h('canvas', {
      width: Math.round(picture.width * factor),
      height: Math.round(picture.height * factor),
    })
    canvas.getContext('2d').drawImage(picture, 0, 0, canvas.width, canvas.height)
    picture.close()
    const data = await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', 0.9))
    return data ? new File([data], file.name.replace(/\.\w+$/, '.jpg'), { type: 'image/jpeg' }) : file
  } catch {
    return file
  }
}

/* -------------------------------------------------------------------- page */

/**
 * /import
 *
 * `inputBox` holds the form for the chosen source. `result` below it shows progress, the problem, or the recipe to check.
 */
export default async function importPage(root, params) {
  const sources = state.site.offline ? SOURCES.filter(([name]) => name !== 'link') : SOURCES
  let source = sources[0][0]
  let last = {} // what was read most recently, so AI can be asked to read the same thing
  let request = 0
  const title = h('h1', 'Add recipes')
  const inputBox = h('div')
  const result = h('div')
  /** What goes for everything that is added at once. */
  const options = { visibility: '', collection_id: '' }
  const { collections } = await api('/api/collections')
  const mine = collections.filter((collection) => collection.can_edit)

  /** Sends something to be read. Photos and files travel as they are, everything else as JSON. */
  function send(what) {
    if (what.item) return api(`/api/import/batch/${what.item}`, 'POST')
    if (!what.photos && !what.page) return api('/api/import', 'POST', what)
    const form = new FormData()
    for (const file of what.photos || [what.page]) form.append('file', file)
    if (what.force_ai) form.append('force_ai', '1')
    return api(what.photos ? '/api/import/photo' : '/api/import/file', 'POST', form)
  }

  /** Reads a link, a text or a file and shows what was found, to check before it is saved. */
  async function read(what) {
    const mine = ++request
    last = what
    const wait = what.force_ai
      ? 'The AI is reading it. This can take a minute on a small computer.'
      : 'Reading the recipe…'
    const busy = h('div.busy', { role: 'status' }, h('i.spinner'), h('span', wait))
    fill(result, busy)
    // A plain request takes a second or two. When it takes longer, the browser next door is opening the page.
    const slow = setTimeout(() => {
      if (what.url && !what.html)
        busy.lastChild.textContent = 'Opening the page in a real browser. This can take half a minute…'
    }, 5000)
    try {
      const recipe = await send(what)
      if (mine === request && params.isOpen()) showRecipe(recipe)
    } catch (error) {
      if (mine === request && params.isOpen()) showProblem(error)
    } finally {
      clearTimeout(slow)
    }
  }
  /** Offers AI for what was just read. Not for something from the list, because that is read on the server. */
  const aiButton = (label) =>
    state.site.ai &&
    (last.url || last.text || last.html || last.photos || last.page) &&
    h('button.btn', { type: 'button', onclick: () => read({ ...last, force_ai: true }) }, icon('spark'), label)

  /** The recipe that was found, in the form, ready to be corrected and saved. */
  function showRecipe(recipe) {
    title.textContent = 'Check the recipe'
    fill(inputBox)
    const { item } = last
    const startAgain = () => {
      last = {} // so the next recipe doesn't get this one's link
      if (item) return showBatch()
      title.textContent = 'Add recipes'
      return choose(source)
    }
    const ignored = recipe.ignored_keywords
    const onsave = async (data) => {
      const answer = await api('/api/recipes', 'POST', data)
      if (item) await api('/api/import/batch', 'DELETE', { ids: [item] }) // it has been dealt with
      return answer
    }
    const form = recipeForm({ ...recipe, unsaved: true }, { onsave })
    fill(
      result,
      h(
        'div.stack.loose',
        h(
          'div.stack.tight',
          h('p', `Read from ${recipe.read_from}. Nothing is saved until you press Save recipe.`),
          recipe.duplicate &&
            h(
              'p.note.warn',
              recipe.duplicate.why === 'link'
                ? 'You already have this one: '
                : 'This looks like one you already have: ',
              h('a', { href: `/recipe/${recipe.duplicate.id}` }, recipe.duplicate.title),
              '. Saving will add a second one.',
            ),
          recipe.warnings.map((warning) => h('p.note.warn', warning)),
          h(
            'div.row',
            !recipe.methods.includes('ai') && aiButton('Clean up with AI'),
            h('button.btn.quiet', { type: 'button', onclick: startAgain }, item ? 'Back to the list' : 'Start again'),
          ),
          ignored.length > 0 &&
            h(
              'details',
              h('summary', `${plural(ignored.length, 'label')} from the site left out`),
              h('p.help', `${ignored.join(', ')}. These don’t match a standard tag.`),
            ),
          recipe.raw_text && h('details', h('summary', 'Text found'), h('p.pre.soft', recipe.raw_text)),
        ),
        form,
      ),
    )
    scrollTo(0, 0)
  }

  /** The recipes that a page links to, to add the ones somebody wants. */
  function chooseLinks(links) {
    const chosen = new Set(links.map((link) => link.url))
    const button = h(
      'button.btn.main',
      { type: 'button', onclick: guard(() => readMany([...chosen])) },
      `Add ${plural(chosen.size, 'recipe')}`,
    )
    const count = () => {
      button.disabled = !chosen.size
      button.textContent = `Add ${plural(chosen.size, 'recipe')}`
    }
    const row = (link) => {
      const press = (on) => (on ? chosen.add(link.url) : chosen.delete(link.url), count())
      return h(
        'label.line',
        h('input', { type: 'checkbox', checked: true, onchange: (event) => press(event.target.checked) }),
        h('span.grow', link.title, h('span.help', new URL(link.url).hostname.replace(/^www\./, ''))),
      )
    }
    return h('section.stack', h('h2', 'Which ones do you want?'), h('div', links.map(row)), h('div', button))
  }

  /** The recipes in a document that holds more than one. They are saved in the background, like all files. */
  function severalInFile(titles) {
    const file = last.page
    return h(
      'section.stack',
      h(
        'ul.found-titles',
        titles.slice(0, 60).map((title) => h('li', title)),
      ),
      titles.length > 60 && h('p.soft', `And ${titles.length - 60} more.`),
      batchOptions(),
      h(
        'div',
        h(
          'button.btn.main',
          { type: 'button', onclick: guard(() => sendMany([file])) },
          `Add all ${titles.length} recipes`,
        ),
      ),
    )
  }

  /** Says what went wrong, and offers the ways that can still work. */
  function showProblem(error) {
    const canTryAnother = ['blocked', 'no_browser', 'busy', 'no_recipe', 'unreachable', 'links', 'offline'].includes(
      error.code,
    )
    const needsPerson = canTryAnother && last.url && !last.html && !['links', 'offline'].includes(error.code)
    const openHere = guard(async () => {
      const page = await openRemote(last.url.includes('://') ? last.url : `https://${last.url}`)
      if (page) read(page)
    })
    const isSeveral = error.code === 'several' // not a problem at all, there is only something to choose
    const switchTo = (name, iconName, label) =>
      source !== name && h('button.btn', { type: 'button', onclick: () => choose(name) }, icon(iconName), label)
    fill(
      result,
      h(
        'div.stack',
        h('p.note', { role: 'alert', class: isSeveral ? '' : 'bad' }, error.message),
        error.code === 'links' && chooseLinks(error.links),
        isSeveral && severalInFile(error.titles),
        needsPerson &&
          h(
            'section.stack',
            state.site.browser &&
              h(
                'div.stack',
                h('h2', 'Open it in Ladle'),
                h(
                  'p',
                  'You see the page as the browser of this server shows it. If the site asks whether you are a person, answer that, and the recipe is read.',
                ),
                h('div', h('button.btn.main', { type: 'button', onclick: openHere }, 'Open the page in Ladle')),
              ),
            !state.site.browser && !state.site.offline && browserHelp(),
            h('h2', state.site.browser ? 'If that doesn’t work: your own browser' : 'Open it in your own browser'),
            h(
              'p',
              'The site may open for you even though it turned this server away. These two send the page from there.',
            ),
            h('details', h('summary', 'Bookmark button, nothing to install'), bookmarkHelp()),
            h('details', { open: !state.site.browser }, h('summary', 'Browser extension'), extensionHelp()),
          ),
        canTryAnother && h('h2', 'Or another way'),
        !isSeveral &&
          h(
            'div.row',
            error.code === 'no_recipe' && !last.force_ai && aiButton('Read with AI'),
            switchTo('text', 'copy', 'Paste the text'),
            switchTo('file', 'camera', 'Use a photo or file'),
            h('a.btn', { href: '/new' }, icon('edit'), 'Type it in'),
          ),
      ),
    )
    result.scrollIntoView({ block: 'nearest', behavior: 'smooth' }) // the help above it can fill a small screen
  }

  /** The list of what is being added. */
  const showBatch = guard(async () => {
    request++
    fill(inputBox)
    title.textContent = 'Adding recipes'
    await followBatch(result, params, addMore, (item) => read({ item: item.id }))
  })
  const addMore = () => {
    title.textContent = 'Add recipes'
    choose(source)
  }
  const chosenOptions = () => {
    const { visibility, collection_id } = options
    return { ...(visibility && seenByValues(visibility)), ...(collection_id && { collection_id }) }
  }

  /** Adds several links at once. The server reads them, so the page can be closed meanwhile. */
  async function readMany(links) {
    await api('/api/import/batch', 'POST', { urls: links, ...chosenOptions() })
    await showBatch()
  }

  /** Sends files one after another. The server reads each as soon as it is there. */
  async function sendMany(files) {
    const total = files.reduce((sum, file) => sum + file.size, 0)
    const bar = h('div.progress', h('i'))
    const text = h('p', { role: 'status' })
    fill(inputBox)
    fill(result, h('div.stack', text, bar))
    let sent = 0
    let isFirst = true
    const problems = []
    for (const [index, file] of files.entries()) {
      text.textContent =
        files.length > 1 ? `Sending ${index + 1} of ${files.length}: ${file.name}` : `Sending ${file.name}`
      const show = (loaded) => (bar.firstChild.style.width = `${(100 * (sent + loaded)) / (total || 1)}%`)
      try {
        await sendFile(file, { ...chosenOptions(), ...(!isFirst && { more: '1' }) }, show)
        isFirst = false
      } catch (error) {
        problems.push(error.message)
      }
      sent += file.size
    }
    if (problems.length) toast(problems.slice(0, 3).join(' '))
    if (isFirst) return addMore() // none arrived
    return showBatch()
  }

  /* one small form for each source */

  /** What can be chosen for everything at once. */
  const batchOptions = () =>
    h(
      'div.fields.batch-options',
      field(
        'Who can see them',
        select(
          [['', 'My usual choice'], ...seenByChoices()],
          options.visibility,
          (value) => (options.visibility = value),
        ),
      ),
      mine.length > 0 &&
        field(
          'Put them in',
          select(
            [['', 'No collection'], ...mine.map((collection) => [collection.id, collection.name])],
            options.collection_id,
            (value) => (options.collection_id = value),
          ),
        ),
    )

  const forms = {
    link() {
      const input = h('textarea.link-box', {
        placeholder: 'https://',
        'aria-label': 'Recipe links',
        rows: 3,
        oninput: update,
        onkeydown: (event) => {
          if (event.key !== 'Enter' || event.shiftKey || links().length > 1) return
          event.preventDefault() // Enter sends a single link. Several are easier to edit with new lines.
          input.form.requestSubmit()
        },
      })
      let checkFirst = true
      const links = () => [...new Set(input.value.split(/[\s,]+/).filter((word) => /[./]/.test(word)))]
      const button = h('button.btn.main', 'Get recipe')
      const more = h('div.stack')
      const one = checkbox('Let me check it before it is saved', true, (on) => ((checkFirst = on), update()))
      /** Says on the button what it is going to do: one recipe or several, to check first or to save at once. */
      function update() {
        const count = links().length
        const saves = count > 1 || !checkFirst
        button.textContent = count > 1 ? `Add ${count} recipes` : saves ? 'Add recipe' : 'Get recipe'
        one.hidden = count > 1
        if (saves && !more.childElementCount) fill(more, batchOptions())
        if (!saves) fill(more)
      }
      setTimeout(() => input.focus())
      const submit = guard(async (event) => {
        event.preventDefault()
        const found = links()
        if (!found.length) throw new Error('Paste a link first.')
        if (found.length > 1 || !checkFirst) return readMany(found)
        return read({ url: found[0] })
      })
      return h(
        'form.stack',
        { onsubmit: submit },
        field(
          'Recipe links',
          input,
          'One link, or as many as you like: up to 5,000 at a time. Several are saved by themselves, in the background.',
        ),
        one,
        more,
        h('div.row', button),
      )
    },
    text() {
      const input = h('textarea.tall', { 'aria-label': 'Recipe text' })
      const submit = guard(async (event) => {
        event.preventDefault()
        const text = input.value
        if (!text.trim()) throw new Error('Paste the recipe first.')
        const isHtml = /<html|<body|<div|<script/i.test(text)
        return read({ [isHtml ? 'html' : 'text']: text, url: last.url }) // keep the link of a page that was blocked
      })
      return h(
        'form.stack',
        { onsubmit: submit },
        field('Recipe text', input, 'From an email, a document or a web page. A page’s source code works too.'),
        h('div.row', h('button.btn.main', 'Read text')),
      )
    },
    file() {
      let files = []
      let checkFirst = true
      let isOneRecipe = false // whether several photos are the pages of one recipe
      const chosen = h('p.soft', { role: 'status' })
      const button = h('button.btn.main', { disabled: true }, 'Add')
      const more = h('div.stack')
      const one = checkbox('Let me check it before it is saved', true, (on) => ((checkFirst = on), update()))
      const together = checkbox('These photos are one recipe', false, (on) => ((isOneRecipe = on), update()))
      const pages = h('div.pages')
      const isPhoto = (file) =>
        file.type.startsWith('image/') || /\.(jpe?g|png|webp|gif|bmp|heic|heif|avif|tiff?)$/i.test(file.name)
      const isDocument = (file) => /\.(html?|mhtml|txt|md|pdf|docx|odt|rtf|epub|eml|webarchive)$/i.test(file.name)
      const allPhotos = () => files.length > 0 && files.every(isPhoto)
      const single = () =>
        (files.length === 1 && (isPhoto(files[0]) || isDocument(files[0]))) || (allPhotos() && isOneRecipe)
      const input = h('input', {
        type: 'file',
        multiple: true,
        'aria-label': 'Photos and files',
        onchange: () => (take([...input.files]), (input.value = '')),
      })
      // "capture" opens the camera itself on a phone or tablet. Elsewhere it is the same as choosing a file.
      const camera = h('input.sr-only', {
        type: 'file',
        accept: 'image/*',
        capture: 'environment',
        'aria-label': 'Take a photo',
        onchange: () => {
          if (!camera.files.length) return
          isOneRecipe = true // more photos after this one are more pages of the same recipe
          together.querySelector('input').checked = true
          take([...files.filter(isPhoto), ...camera.files])
          camera.value = ''
        },
      })
      const cameraText = h('span', 'Take a photo')
      const cameraButton = h('label.btn.big.take-photo', camera, icon('camera'), cameraText)

      const take = guard(async (added) => {
        chosen.textContent = added.length ? 'Getting them ready…' : ''
        files = await Promise.all(added.map((file) => (isPhoto(file) ? readyPhoto(file) : file)))
        update()
      })
      /** The photos in a row, so that a bad one can be seen and left out. */
      function drawPages() {
        const page = (file, index) => {
          const address = URL.createObjectURL(file)
          const gone = () => URL.revokeObjectURL(address)
          return h(
            'figure',
            h('img', { src: address, alt: `Photo ${index + 1}`, onload: gone, onerror: gone }),
            h(
              'button',
              {
                type: 'button',
                'aria-label': `Leave out photo ${index + 1}`,
                onclick: () => ((files = files.filter((other) => other !== file)), update()),
              },
              icon('x'),
            ),
          )
        }
        fill(pages, allPhotos() && files.length <= 12 && files.map(page))
      }
      /** Shows which files were chosen, and how large they are together. */
      function update() {
        const megabytes = files.reduce((sum, file) => sum + file.size, 0) / 1_048_576
        const size = megabytes >= 0.1 ? `, ${megabytes < 10 ? megabytes.toFixed(1) : Math.round(megabytes)} MB` : ''
        chosen.textContent = files.length > 1 ? `${files.length} files${size}` : files[0] ? files[0].name + size : ''
        const saves = files.length > 0 && !(single() && checkFirst)
        one.hidden = !single()
        together.hidden = !(allPhotos() && files.length > 1 && files.length <= 12)
        button.disabled = !files.length
        button.textContent = saves
          ? 'Add to my recipes'
          : files.length
            ? isPhoto(files[0])
              ? files.length > 1
                ? `Read ${files.length} photos`
                : 'Read photo'
              : 'Read file'
            : 'Add'
        cameraText.textContent = allPhotos() ? 'Take the next page' : 'Take a photo'
        aiButton.hidden = !state.site.ai || saves || !allPhotos()
        if (saves && !more.childElementCount) fill(more, batchOptions())
        if (!saves) fill(more)
        drawPages()
      }
      /** For handwriting, which the reader on this server can't make out. */
      const aiButton = h(
        'button.btn',
        { type: 'button', onclick: () => read({ photos: files, force_ai: true }) },
        icon('spark'),
        'Read with AI',
      )
      const submit = guard(async (event) => {
        event.preventDefault()
        if (!files.length) throw new Error('Choose a file first.')
        if (!(single() && checkFirst)) return sendMany(files)
        return read(isPhoto(files[0]) ? { photos: files } : { page: files[0] })
      })
      const zone = h(
        'label.drop-zone.big',
        {
          ondragover: (event) => (event.preventDefault(), zone.classList.add('over')),
          ondragleave: () => zone.classList.remove('over'),
          ondrop: (event) => {
            event.preventDefault()
            zone.classList.remove('over')
            take([...event.dataTransfer.files])
          },
        },
        icon('download'),
        h('b', 'Choose files, or drop them here'),
        input,
        chosen,
      )
      update()
      const kind = (name, text) => h('div', h('dt', name), h('dd', text))
      return h(
        'form.stack',
        { onsubmit: submit },
        matchMedia('(pointer: coarse)').matches && cameraButton,
        zone,
        pages,
        together,
        one,
        more,
        h('div.row', button, aiButton),
        h(
          'dl.kinds',
          kind(
            'Photos',
            'Cookbook pages, printed cards and screenshots, as many as you like. Hold the camera straight above the page, in good light. Handwriting needs AI.',
          ),
          kind(
            'Documents',
            'PDF, also scanned ones, Word (.docx), LibreOffice (.odt), RTF, text and e-books (.epub). A whole cookbook is split into its recipes.',
          ),
          kind(
            'Saved pages',
            '.html, .mhtml, .webarchive and .eml files, or a zip of them. A list of links or your saved bookmarks works too.',
          ),
          kind('Paprika', 'Settings, Export recipes: the .paprikarecipes file.'),
          kind('Mealie', 'A backup, or a zip of exported recipes.'),
          kind('Tandoor', 'The zip from Export with the format “Default”.'),
          kind(
            'Other apps',
            'Mela, Recipe Keeper, Nextcloud Cookbook, Plan to Eat, tables (.csv), and .json files in the schema.org form.',
          ),
        ),
      )
    },
  }

  /** Changes to another way of adding: a link, a file, a photo, text, or typing it in. */
  function choose(name) {
    source = name
    request++ // forget anything still being read
    fill(result)
    fill(inputBox, h('div.stack.loose', segmented(sources, source, choose, 'Where the recipe is'), forms[source]()))
  }

  choose(params.get('source') === 'file' ? 'file' : sources[0][0])
  fill(
    root,
    h('div.page-head', title, h('a.btn', { href: '/new' }, icon('edit'), 'Type it in')),
    h('div.stack.loose.import', inputBox, result),
  )

  // Things from an earlier visit that are still being added, or that need a look
  const batch = await api('/api/import/batch')
  const open = batch.items.filter((item) => !['added', 'duplicate', 'opened'].includes(item.state))
  const isAsked = [...params.keys()].some((name) => name !== 'source')
  if (open.length && !isAsked) {
    const text = batch.busy
      ? 'Recipes are being added. '
      : `${plural(open.length, 'item')} from last time ${open.length === 1 ? 'needs' : 'need'} a look. `
    fill(result, h('p.note', text, h('button.link', { type: 'button', onclick: showBatch }, 'Show')))
  }

  // Opened from a phone's Share button: the link can arrive in any of these.
  const shared = [params.get('url'), params.get('text'), params.get('title')].filter(Boolean).join(' ')
  const link = shared.match(/https?:\/\/\S+/)
  if (link) read({ url: link[0] })

  if (params.get('from') === 'browser' && window.opener) return waitForPage()

  /** The other half of the bookmark button: say we're ready, then take the page it sends. */
  function waitForPage() {
    fill(result, h('div.busy', { role: 'status' }, h('i.spinner'), 'Waiting for the page…'))
    const receive = (event) => {
      const fromBookmark =
        event.source === window.opener && event.data?.ladle === 1 && typeof event.data.html === 'string'
      if (!fromBookmark) return
      removeEventListener('message', receive)
      read({ html: event.data.html, url: String(event.data.url || '') })
    }
    addEventListener('message', receive)
    window.opener.postMessage('ladle-ready', '*') // says nothing private, and we can't know the site's address
    return () => removeEventListener('message', receive)
  }
}
