/**
 * Bringing recipes in: from a link, several links, pasted text, a photo, a file, or a page sent by the
 * bookmark button. A single recipe is always shown for checking before it is saved.
 */
import { api, state } from '../api.js'
import { fill, h, icon } from '../dom.js'
import { plural } from '../format.js'
import { field, guard, segmented, toast } from '../widgets.js'
import { recipeForm } from './edit.js'

const SOURCES = [
  ['link', 'Link'],
  ['text', 'Text'],
  ['photo', 'Photo'],
  ['file', 'File'],
]

/* --------------------------------------------------------- bookmark button */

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
      'Some sites only open for a real browser, or need you to sign in. This button sends the page you are looking at to this site. Drag it to your bookmarks bar.',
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

/* ------------------------------------------------------------ many at once */

/** What each state of a link is called, and in which order the groups are shown. Added ones go last. */
const STATES = [
  ['similar', 'Looks like one you have'],
  ['incomplete', 'Not a whole recipe'],
  ['failed', "Couldn't be read"],
  ['reading', 'Reading now'],
  ['waiting', 'Waiting'],
  ['duplicate', 'Already here'],
  ['added', 'Added'],
]
const LOOK_AGAIN = 1500 // milliseconds between looking how far it is

/**
 * Shows the links that are being added in the background, and keeps the list up to date until all are done.
 * @param {HTMLElement} place Where to draw it.
 * @param {object} params The page's params, to stop when the person leaves.
 * @param {Function} addMore Called when the person wants to add other links.
 */
async function followBatch(place, params, addMore) {
  const view = h('section.stack.batch')
  const act = (path, method, body) =>
    guard(async () => {
      await api(path, method, body)
      busy = draw(await load())
    })
  const load = () => api('/api/import/batch')
  const open = new Set() // groups the person opened, so redrawing doesn't close them

  /** One link, with what can be done about it. */
  const row = (item) => {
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
        item.title && item.state !== 'added' && h('span.help', item.url),
      ),
      item.state === 'similar' && again('Add anyway', true),
      item.state === 'incomplete' && h('a', { href: `/import?url=${encodeURIComponent(item.url)}` }, 'Look at it'),
      item.state === 'failed' && again('Try again', false),
    )
  }

  /** Draws the list, and tells whether there is more to come. */
  function draw({ items, counts, busy }) {
    const done = items.length - (counts.waiting || 0) - (counts.reading || 0)
    const failed = items.filter((item) => item.state === 'failed').map((item) => item.id)
    const group = ([state, label]) => {
      const rows = items.filter((item) => item.state === state)
      const needsLook = ['similar', 'incomplete', 'failed'].includes(state)
      const box = h(
        'details',
        { open: needsLook || open.has(state), ontoggle: () => (box.open ? open.add(state) : open.delete(state)) },
        h('summary', `${label} (${rows.length})`),
        h('div', rows.map(row)),
      )
      return rows.length > 0 && box
    }
    const bar = h('div.progress', h('i'))
    bar.firstChild.style.width = `${(100 * done) / (items.length || 1)}%`
    fill(
      view,
      h(
        'div',
        { role: 'status' },
        h(
          'h2',
          busy
            ? `${done} of ${plural(items.length, 'link')} done`
            : `Finished: ${counts.added || 0} of ${items.length} added`,
        ),
      ),
      bar,
      busy && h('p.soft', 'This goes on by itself. You can leave this page and come back.'),
      STATES.map(group),
      h(
        'div.row',
        failed.length > 1 &&
          h(
            'button.btn',
            { type: 'button', onclick: act('/api/import/batch/retry', 'POST', { ids: failed }) },
            'Try all failed ones again',
          ),
        !busy && h('button.btn.main', { type: 'button', onclick: addMore }, 'Add more'),
        h(
          'button.btn',
          { type: 'button', onclick: guard(async () => (await api('/api/import/batch', 'DELETE'), addMore())) },
          busy ? 'Stop' : 'Clear this list',
        ),
      ),
    )
    return busy
  }

  let busy = draw(await load())
  fill(place, view)
  const timer = setInterval(async () => {
    if (!params.isOpen() || !place.contains(view)) return clearInterval(timer) // something else is shown now
    if (busy) busy = await load().then(draw, () => true) // no connection for a moment: look again later
  }, LOOK_AGAIN)
}

/* -------------------------------------------------------------------- page */

/**
 * /import
 *
 * `inputBox` holds the form for the chosen source. `result` below it shows progress, the problem, or the recipe to check.
 */
export default async function importPage(root, params) {
  let source = 'link'
  let last = {} // what was read most recently, so AI can be asked to read the same thing
  let request = 0
  const title = h('h1', 'Add a recipe')
  const inputBox = h('div')
  const result = h('div')

  /** Sends something to be read. A photo travels as a file, everything else as JSON. */
  function send(what) {
    if (!what.photo) return api('/api/import', 'POST', what)
    const form = new FormData()
    form.append('file', what.photo)
    if (what.force_ai) form.append('force_ai', '1')
    return api('/api/import/photo', 'POST', form)
  }

  async function read(what) {
    const mine = ++request
    last = what
    const wait = what.force_ai
      ? 'The AI is reading it. This can take a minute on a small computer.'
      : 'Reading the recipe…'
    fill(result, h('div.busy', { role: 'status' }, h('i.spinner'), wait))
    try {
      const recipe = await send(what)
      if (mine === request && params.isOpen()) showRecipe(recipe)
    } catch (error) {
      if (mine === request && params.isOpen()) showProblem(error)
    }
  }
  /** Offers AI for what was just read. Not for a file, because that isn't kept to be read again. */
  const aiButton = (label) =>
    state.site.ai &&
    (last.url || last.text || last.html || last.photo) &&
    h('button.btn', { type: 'button', onclick: () => read({ ...last, force_ai: true }) }, icon('spark'), label)

  /** The recipe that was found, in the form, ready to be corrected and saved. */
  function showRecipe(recipe) {
    title.textContent = 'Check the recipe'
    fill(inputBox)
    const startAgain = () => {
      last = {} // so the next recipe doesn't get this one's link
      title.textContent = 'Add a recipe'
      choose(source)
    }
    const ignored = recipe.ignored_keywords
    const form = recipeForm({ ...recipe, unsaved: true }, { onsave: (data) => api('/api/recipes', 'POST', data) })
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
            h('button.btn.quiet', { type: 'button', onclick: startAgain }, 'Start again'),
          ),
          ignored.length > 0 &&
            h(
              'details',
              h('summary', `${plural(ignored.length, 'label')} from the site left out`),
              h('p.help', `${ignored.join(', ')}. These don’t match a standard tag.`),
            ),
          recipe.raw_text && h('details', h('summary', 'Text found in the photo'), h('p.pre.soft', recipe.raw_text)),
        ),
        form,
      ),
    )
    scrollTo(0, 0)
  }

  /** Says what went wrong, and offers the ways that can still work. */
  function showProblem(error) {
    const canTryAnother = ['blocked', 'busy', 'no_recipe', 'unreachable'].includes(error.code)
    const switchTo = (name, iconName, label) =>
      source !== name && h('button.btn', { type: 'button', onclick: () => choose(name) }, icon(iconName), label)
    fill(
      result,
      h(
        'div.stack',
        h('p.note.bad', { role: 'alert' }, error.message),
        canTryAnother && h('p', 'You can still get it in one of these ways.'),
        h(
          'div.row',
          error.code === 'no_recipe' && !last.force_ai && aiButton('Read it with AI'),
          switchTo('text', 'copy', 'Paste the text'),
          switchTo('photo', 'camera', 'Use a photo'),
          h('a.btn', { href: '/new' }, icon('edit'), 'Type it in'),
        ),
        canTryAnother &&
          source === 'link' &&
          h('section.stack', h('h2', 'Send the page from your browser'), bookmarkHelp()),
      ),
    )
  }

  /** Adds several links at once. The server reads them, so the page can be closed meanwhile. */
  async function readMany(links) {
    await api('/api/import/batch', 'POST', { urls: links })
    fill(inputBox)
    title.textContent = 'Adding recipes'
    await followBatch(result, params, addMore)
  }
  const addMore = () => {
    title.textContent = 'Add a recipe'
    choose('link')
  }

  /* one small form for each source */

  /** Wraps an input in a form. `run` gets called when it is sent. */
  const form = (label, input, help, button, run, extra) =>
    h(
      'form.stack',
      { onsubmit: guard(async (event) => (event.preventDefault(), run())) },
      field(label, input, help),
      h('div.row', h('button.btn.main', button), extra),
    )

  const forms = {
    link() {
      const input = h('textarea.link-box', {
        placeholder: 'https://',
        'aria-label': 'Recipe link',
        rows: 1,
        onkeydown: (event) => {
          if (event.key !== 'Enter' || event.shiftKey) return
          event.preventDefault() // Enter sends. Links pasted on separate lines still arrive as they are.
          input.form.requestSubmit()
        },
      })
      setTimeout(() => input.focus())
      return form(
        'Recipe link',
        input,
        'Paste one link to check it first, or up to 1,000 to add them all at once.',
        'Get recipe',
        () => {
          const links = [...new Set(input.value.split(/\s+/).filter(Boolean))]
          if (!links.length) throw new Error('Paste a link first.')
          return links.length > 1 ? readMany(links) : read({ url: links[0] })
        },
      )
    },
    text() {
      const input = h('textarea.tall', { 'aria-label': 'Recipe text' })
      return form(
        'Recipe text',
        input,
        'From an email, a document or a web page. A page’s source code works too.',
        'Read text',
        () => {
          const text = input.value
          if (!text.trim()) throw new Error('Paste the recipe first.')
          const isHtml = /<html|<body|<div|<script/i.test(text)
          return read({ [isHtml ? 'html' : 'text']: text, url: last.url }) // keep the link of a page that was blocked
        },
      )
    },
    photo() {
      const input = h('input', { type: 'file', accept: 'image/*', 'aria-label': 'Photo of a recipe' })
      const run = (withAi) => {
        if (!input.files[0]) throw new Error('Choose a photo first.')
        return read({ photo: input.files[0], ...(withAi && { force_ai: true }) })
      }
      const ai =
        state.site.ai &&
        h('button.btn', { type: 'button', onclick: guard(async () => run(true)) }, icon('spark'), 'Read with AI')
      return form(
        'Photo of a recipe',
        input,
        'A cookbook page, a printed card or a screenshot. It is read on this server. Handwriting needs AI.',
        'Read photo',
        () => run(false),
        ai,
      )
    },
    file() {
      const input = h('input', { type: 'file', accept: '.json,.html,.htm', 'aria-label': 'File' })
      return form(
        'File',
        input,
        'A saved web page (.html), or a .json file of recipes in the standard schema.org format.',
        'Read file',
        async () => {
          if (!input.files[0]) throw new Error('Choose a file first.')
          const data = new FormData()
          data.append('file', input.files[0])
          last = {}
          try {
            const answer = await api('/api/import/file', 'POST', data)
            if (answer.saved === undefined) return showRecipe(answer) // a web page: one recipe to check
            const skipped = answer.skipped.length > 0 && h('p.help', `Left out: ${answer.skipped.join('; ')}`)
            fill(
              result,
              h(
                'div.note',
                `Added ${plural(answer.saved, 'recipe')}. `,
                h('a', { href: '/?mine=1' }, 'See them'),
                skipped,
              ),
            )
          } catch (error) {
            showProblem(error)
          }
        },
      )
    },
  }

  function choose(name) {
    source = name
    request++ // forget anything still being read
    fill(result)
    fill(inputBox, h('div.stack.loose', segmented(SOURCES, source, choose, 'Where the recipe is'), forms[source]()))
  }

  choose('link')
  fill(
    root,
    h('div.page-head', title, h('a.btn', { href: '/new' }, icon('edit'), 'Type it in')),
    h('div.stack.loose.import', inputBox, result),
  )

  // Links from an earlier visit that are still being added, or that need a look
  const batch = await api('/api/import/batch')
  const needsLook = batch.items.some((item) => !['added', 'duplicate'].includes(item.state))
  const isAsked = [...params.keys()].length > 0
  if (needsLook && !isAsked) {
    const count = batch.items.length - (batch.counts.added || 0) - (batch.counts.duplicate || 0)
    const show = guard(async () => {
      fill(inputBox)
      title.textContent = 'Adding recipes'
      await followBatch(result, params, addMore)
    })
    const text = batch.busy
      ? 'Recipes are being added. '
      : `${plural(count, 'link')} from last time ${count === 1 ? 'needs' : 'need'} a look. `
    fill(result, h('p.note', text, h('button.link', { type: 'button', onclick: show }, 'Show')))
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
