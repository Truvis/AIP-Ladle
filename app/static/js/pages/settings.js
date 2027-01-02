/** Settings: your own (every member), and the site, people and standard names (admins). */
import { api, forgetPerson, loadSession, LOOK, setLook, state } from '../api.js'
import { fill, h, icon } from '../dom.js'
import { capital, plural } from '../format.js'
import { reload } from '../router.js'
import {
  confirmAction,
  copyText,
  dialog,
  field,
  guard,
  segmented,
  select,
  suggestBox,
  toast,
  toggle,
} from '../widgets.js'
import { editFoodFacts } from '../nutrition.js'
import { download } from '../share.js'
import { bookmarkHelp, extensionHelp } from './import.js'
import { mailSection } from './mail.js'

/** Draws the title and tabs that all these pages share. */
export function layout(root, current, ...sections) {
  const tabs = [
    ['/settings', 'My account'],
    ['/settings/households', 'Households'],
  ]
  if (state.user.admin)
    tabs.push(
      ['/settings/site', 'Site and AI'],
      ['/settings/people', 'People'],
      ['/settings/names', 'Standard names'],
      ['/settings/nutrition', 'Nutrition'],
      ['/settings/substitutes', 'Substitutes'],
      ['/settings/databases', 'Food databases'],
      ['/settings/tools', 'Tools'],
      ['/settings/backup', 'Backup'],
    )
  tabs.push(['/settings/about', 'About'])
  const waiting = { '/settings/names': state.site.to_review, '/settings/tools': state.site.problems }
  const tab = ([address, label]) =>
    h(
      'a',
      { href: address, 'aria-current': address === current && 'page' },
      label,
      waiting[address] > 0 && h('span.count', String(waiting[address])),
    )
  root.classList.add('settings')
  fill(
    root,
    h('div.page-head', h('h1', 'Settings')),
    h('nav.tabs', { 'aria-label': 'Settings' }, tabs.map(tab)),
    sections,
  )
  // On a phone the tabs don't all fit, so bring the current one into view once the page is on the screen.
  const now = root.querySelector('.tabs [aria-current]')
  const shown = new ResizeObserver(() => {
    if (!now.offsetWidth) return
    now.parentElement.scrollLeft = now.offsetLeft - 20
    shown.disconnect()
  })
  if (now) shown.observe(now.parentElement)
}

/** A block with a heading on the left and controls on the right. */
export const section = (title, help, ...content) =>
  h('section.setting', h('div', h('h2', title), help && h('p.help', help)), h('div.stack', content))

/** A label above a control that isn't a plain input. */
const labelled = (label, control, help) => h('div.field', h('span.label', label), control, help && h('span.help', help))

/* --------------------------------------------------------------------- you */

/** /settings */
export default async function yourSettingsPage(root) {
  const user = state.user
  const setPreference = (name) =>
    guard(async (value) => {
      await api('/api/me', 'PATCH', { prefs: { [name]: value } })
      user.prefs[name] = value
      if (name in LOOK) setLook(name, value)
      if (name === 'pattern') strength.hidden = value === 'plain'
      toast('Saved')
    })

  const name = h('input', { value: user.name })
  const saveName = guard(async (event) => {
    event.preventDefault()
    await api('/api/me', 'PATCH', { name: name.value })
    await loadSession()
    toast('Saved')
  })

  const oldPassword = h('input', { type: 'password', autocomplete: 'current-password' })
  const newPassword = h('input', { type: 'password', autocomplete: 'new-password', minlength: 8 })
  const savePassword = guard(async (event) => {
    event.preventDefault()
    await api('/api/me', 'PATCH', { password: oldPassword.value, new_password: newPassword.value })
    oldPassword.value = newPassword.value = ''
    toast('Password changed. Other devices were signed out.')
  })

  const email = h('input', { type: 'email', autocomplete: 'email', value: user.email })
  const emailPassword = h('input', { type: 'password', autocomplete: 'current-password' })
  const passwordField = h('div', { hidden: true }, field('Your password', emailPassword, 'To be sure it is you.'))
  email.addEventListener('input', () => (passwordField.hidden = email.value.trim() === user.email))
  const saveEmail = guard(async (event) => {
    event.preventDefault()
    await api('/api/me', 'PATCH', { email: email.value, password: emailPassword.value })
    await loadSession()
    toast('Saved')
    reload()
  })
  const signOutOthers = guard(async () => {
    await api('/api/me', 'PATCH', { sign_out_others: true })
    toast('Your other devices were signed out')
  })

  const forgetSites = guard(async () => {
    await api('/api/import/visit', 'DELETE')
    toast('Deleted. Those sites may ask you again')
  })
  const signOut = guard(async () => {
    await api('/api/logout', 'POST')
    forgetPerson()
    location.href = '/'
  })

  const feed = h('div.stack')
  /** Shows the address with which other calendars follow this one, or the button that makes it. */
  function drawFeed() {
    const address = `${location.origin}/calendar/${state.site.feed}.ics`
    const turn = (on) =>
      guard(async () => {
        const answer = await api('/api/plan/feed', 'POST', { on })
        state.site.feed = answer.token
        drawFeed()
      })
    fill(
      feed,
      state.site.feed
        ? [
            h('input', { readonly: true, value: address, 'aria-label': 'Calendar address' }),
            h(
              'div.row',
              h('button.btn', { type: 'button', onclick: () => copyText(address) }, icon('copy'), 'Copy address'),
              h('button.btn.danger', { type: 'button', onclick: turn(false) }, 'Switch off'),
            ),
          ]
        : h(
            'div',
            h('button.btn', { type: 'button', onclick: turn(true) }, icon('calendar'), 'Create calendar address'),
          ),
    )
  }
  drawFeed()

  const themes = [
    ['auto', 'Match device'],
    ['light', 'Light'],
    ['dark', 'Dark'],
  ]
  const patterns = [
    ['wood', 'Wood'],
    ['herbs', 'Herbs'],
    ['gingham', 'Checks'],
    ['plain', 'Plain'],
  ]
  const strengths = [
    ['soft', 'Soft'],
    ['medium', 'Medium'],
    ['strong', 'Strong'],
  ]
  const look = (name) => user.prefs[name] || LOOK[name]
  const strength = labelled(
    'How strongly it shows',
    segmented(strengths, look('strength'), setPreference('strength'), 'How strongly it shows'),
  )
  strength.hidden = look('pattern') === 'plain'
  const systems = [
    ['original', 'As written'],
    ['us', 'US'],
    ['metric', 'Metric'],
  ]
  const seenBy = [
    ['public', 'Everyone'],
    ['members', 'Members'],
    ['household', 'My household'],
    ['private', 'Only me'],
  ]
  layout(
    root,
    '/settings',
    section(
      'Account',
      `Signed in as ${user.username}.`,
      h('form.row.end', { onsubmit: saveName }, h('div.grow', field('Your name', name)), h('button.btn', 'Save')),
      h(
        'form.stack',
        { onsubmit: saveEmail },
        h(
          'div.row.end',
          h(
            'div.grow',
            field(
              'Email',
              email,
              'For signing in, a new password when you forget yours, and replies to what you send.',
            ),
          ),
          h('button.btn', 'Save'),
        ),
        passwordField,
      ),
      h(
        'div.row',
        h('button.btn', { type: 'button', onclick: signOut }, 'Sign out'),
        h('button.btn', { type: 'button', onclick: signOutOthers }, 'Sign out my other devices'),
      ),
    ),
    section(
      'Preferences',
      null,
      labelled('Colors', segmented(themes, look('theme'), setPreference('theme'), 'Colors')),
      labelled('Background', segmented(patterns, look('pattern'), setPreference('pattern'), 'Background')),
      strength,
      labelled('Amounts', segmented(systems, user.prefs.units || 'original', setPreference('units'), 'Amounts')),
      labelled(
        'New recipes can be seen by',
        segmented(seenBy, user.prefs.visibility || 'public', setPreference('visibility'), 'New recipes can be seen by'),
        `You can still choose for each recipe. Your household is ${state.site.household} now.`,
      ),
    ),
    section(
      'Duplicates',
      'Finds recipes that are there more than once.',
      h('div', h('a.btn', { href: '/duplicates' }, icon('copy'), 'Look for duplicates')),
    ),
    section('Save from any site', 'For sites that turn this server away.', extensionHelp()),
    section('Bookmark button', 'The same without an extension, one page at a time.', bookmarkHelp()),
    state.site.browser &&
      section(
        'Website cookies',
        'When you open a difficult site inside Ladle, or sign in there, its cookies are kept on this server for you alone. Delete them to start over.',
        h('div', h('button.btn', { type: 'button', onclick: forgetSites }, 'Delete these cookies')),
      ),
    section(
      'Meals in your calendar app',
      'Your phone or computer’s calendar can show planned meals. Anyone with the address can see them.',
      feed,
    ),
    section(
      'Your recipes as a file',
      'Everything as one book in PDF or Word, or only the recipes you added, for another recipe app.',
      h(
        'div.row',
        h(
          'button.btn',
          {
            type: 'button',
            onclick: () => download('Download all recipes', { all: true, title: state.site.site_name }),
          },
          icon('download'),
          'Download as a book',
        ),
        h('a.btn', { href: '/api/export', download: '' }, icon('download'), 'Recipes I added'),
      ),
    ),
    section(
      'Change password',
      null,
      h(
        'form.stack',
        { onsubmit: savePassword },
        h('input', { type: 'text', autocomplete: 'username', value: user.username, hidden: true }), // so password managers know whose it is
        field('Current password', oldPassword),
        field('New password', newPassword, 'At least 8 characters.'),
        h('div', h('button.btn', 'Change password')),
      ),
    ),
  )
}

/* ------------------------------------------------------------- site and AI */

/** What each kind of AI needs, and what the form should suggest. */
const PROVIDERS = {
  ollama: { label: 'Local (Ollama)', address: 'http://ollama:11434' },
  openai: { label: 'OpenAI or compatible', address: 'https://api.openai.com/v1' },
  anthropic: { label: 'Claude', address: 'https://api.anthropic.com' },
}
const KEY_FIRST = 'Fill in the API key, and the models are listed here.'

/**
 * The list to choose a model from. It holds what the service offers, and a way to type the name of another one, for services
 * that don't tell which they have.
 * @param {string} now The name that is saved.
 * @param {boolean} isLocked Whether the environment decides it.
 */
function modelChooser(now, isLocked) {
  const OTHER = ' other' // no model has a name that starts with a space
  let chosen = now
  let isTyped = false
  const help = h('span.help', { role: 'status' })
  const typed = h('input', {
    'aria-label': 'Name of the model',
    placeholder: 'Name of the model',
    autocapitalize: 'none',
  })
  typed.addEventListener('input', () => (chosen = typed.value.trim()))
  const list = h('select', {
    'aria-label': 'Model',
    disabled: isLocked,
    onchange: () => {
      isTyped = list.value === OTHER
      chosen = isTyped ? typed.value.trim() : list.value
      typed.hidden = !isTyped
      if (isTyped) typed.focus()
    },
  })
  const say = (text) => (help.textContent = text)
  /** Shows these models. The one that was chosen stays, also when the service doesn't have it. */
  function offer(models, text) {
    if (!chosen && !isTyped && models.length === 1) chosen = models[0]
    const isGone = chosen && !isTyped && !models.includes(chosen)
    const options = [
      !chosen && !isTyped && ['', models.length ? 'Choose a model' : 'None yet'],
      isGone && [chosen, models.length ? `${chosen} (not offered now)` : chosen],
      ...models.map((name) => [name, name]),
      [OTHER, 'Another one…'],
    ].filter(Boolean)
    fill(
      list,
      options.map(([value, label]) => h('option', { value, selected: value === (isTyped ? OTHER : chosen) }, label)),
    )
    typed.hidden = !isTyped
    say(text ?? (models.length ? '' : 'The service doesn’t have any models yet.'))
  }
  offer([], '')
  return {
    element: h('div.field', h('label.stack.tight', h('span.label', 'Model'), list), typed, help),
    value: () => chosen,
    clear: () => ((chosen = typed.value = ''), (isTyped = false), offer([], '')),
    offer,
    say,
  }
}

/** /settings/site */
export async function siteSettingsPage(root) {
  const { settings, locked } = await api('/api/settings')
  const save = guard(async (values) => {
    await api('/api/settings', 'PUT', values)
    await loadSession()
    toast('Saved')
    reload()
  })
  /** A switch that saves at once. It doesn't redraw the page, so AI details being typed below aren't lost. */
  const setting = (key, title, help) => {
    const row = toggle(title, help, settings[key], async (on) => {
      try {
        await api('/api/settings', 'PUT', { [key]: on })
        await loadSession()
        toast('Saved')
      } catch (error) {
        row.querySelector('input').checked = !on // it wasn't saved, so put the switch back
        toast(error.message)
      }
    })
    return row
  }
  const name = h('input', { value: settings.site_name, disabled: locked.includes('site_name') })

  /* AI */

  let provider = settings.ai_provider
  const address = h('input', { value: settings.ai_url, disabled: locked.includes('ai_url') })
  const model = modelChooser(settings.ai_model, locked.includes('ai_model'))
  const key = h('input', {
    type: 'password',
    autocomplete: 'off',
    placeholder: settings.ai_key_set ? 'Saved. Type to replace it.' : '',
    disabled: locked.includes('ai_key'),
  })
  const aiValues = () => ({
    ai_provider: provider,
    ai_url: address.value.trim(),
    ai_model: model.value(),
    ...(key.value && { ai_key: key.value.trim() }), // left out when empty, so saving doesn't erase the stored key
  })
  let asked = 0
  /** Fills the list of models with what the service offers. Quietly, unless somebody pressed the button. */
  async function loadModels(quietly) {
    const mine = ++asked
    if (provider === 'off') return
    const isSaved = provider === settings.ai_provider && address.value.trim() === settings.ai_url
    const hasKey = key.value || (settings.ai_key_set && isSaved)
    if (quietly && provider !== 'ollama' && !hasKey && !address.value.trim()) return model.say(KEY_FIRST)
    model.say('Asking which models there are…')
    try {
      const answer = await api('/api/settings/ai-test', 'POST', aiValues())
      if (mine !== asked) return
      model.offer(answer.models)
      if (quietly) return
      toast(
        answer.models.length
          ? `Connected. ${plural(answer.models.length, 'model')} available.`
          : 'Connected, but no models are installed yet.',
      )
    } catch (error) {
      if (mine !== asked) return
      model.offer([], error.message)
      if (!quietly) throw error
    }
  }
  const testConnection = guard(async (event) => {
    const button = event.currentTarget
    button.disabled = true
    try {
      await loadModels(false)
    } finally {
      button.disabled = false
    }
  })
  for (const input of [address, key]) input.addEventListener('change', () => loadModels(true))

  const aiForm = h('div.stack')
  /** Shows what the chosen AI service needs to know: an address, a key, a model. */
  function drawAi() {
    const chosen = PROVIDERS[provider]
    address.placeholder = chosen?.address || ''
    const privacy =
      provider === 'ollama'
        ? 'Runs on your own hardware. Nothing leaves your network.'
        : 'The text or photo of a recipe is sent to the address below when AI reads it. Nothing else is sent.'
    fill(
      aiForm,
      chosen && [
        h('p.note', privacy),
        field('Address', address, 'Leave empty for the usual one.'),
        provider !== 'ollama' && field('API key', key, 'Kept on this server and never shown again.'),
        model.element,
      ],
      h(
        'div.row',
        chosen && h('button.btn', { type: 'button', onclick: testConnection }, 'Check connection'),
        h('button.btn.main', { type: 'button', onclick: () => save(aiValues()) }, 'Save AI settings'),
      ),
    )
  }
  drawAi()
  if (settings.ai_provider !== 'off') loadModels(true)
  const chooseProvider = (value) => {
    provider = value
    if (!locked.includes('ai_url')) address.value = '' // an address or model for one service is wrong for another
    if (!locked.includes('ai_model')) model.clear()
    drawAi()
    loadModels(true)
  }
  const providers = [['off', 'Off'], ...Object.entries(PROVIDERS).map(([value, { label }]) => [value, label])]

  layout(
    root,
    '/settings/site',
    section(
      'Site',
      null,
      h(
        'form.row.end',
        { onsubmit: (event) => (event.preventDefault(), save({ site_name: name.value })) },
        h('div.grow', field('Site name', name)),
        h('button.btn', 'Save'),
      ),
    ),
    section(
      'Access',
      null,
      setting('public_browsing', 'Anyone can read public recipes', 'No sign-in needed. They can only look.'),
      setting('open_registration', 'Anyone can create an account', 'If this is off, you add people yourself.'),
      setting(
        'managers_invite',
        'Household managers can invite new people',
        'They get an account and come into that household. If this is off, only admins can invite.',
      ),
      setting(
        'members_create_tags',
        'Members can create new tags',
        'New ones are marked for you to check under Standard names.',
      ),
    ),
    mailSection(settings, locked, save),
    section(
      'AI help with imports',
      'Optional. Most recipe sites import without it.',
      locked.some((name) => name.startsWith('ai')) &&
        h('p.note', 'Some of these are set in the server’s environment and can only be changed there.'),
      locked.includes('ai_provider') ? null : segmented(providers, provider, chooseProvider, 'AI'),
      aiForm,
      provider !== 'off' &&
        setting(
          'ai_auto',
          'Use AI when a page has no readable recipe',
          'If this is off, AI only runs when someone presses the AI button.',
        ),
      provider !== 'off' &&
        setting(
          'ai_nutrition',
          'Let AI look up foods that the nutrition table doesn’t have',
          'It fills in what 100 g of the food contains, once for each food. You can change it under Standard names.',
        ),
    ),
  )
}

/** A table with a row of headings, that can be scrolled sideways when it is too wide. */
export const table = (headings, rows) =>
  h(
    'div.table',
    h(
      'table',
      h(
        'thead',
        h(
          'tr',
          headings.map((heading) => h('th', heading)),
        ),
      ),
      h('tbody', rows),
    ),
  )

/* ---------------------------------------------------------- standard names */

const TAG_KINDS = ['course', 'cuisine', 'diet', 'method', 'occasion', 'ingredient', 'staple', 'other'].map((kind) => [
  kind,
  capital(kind),
])
const MOST_ROWS = 150 // more than this is slow to draw, and nobody scrolls that far without searching

/** Said under a table that was cut off, so nobody thinks the rest is missing. */
const cutOff = (count) =>
  count > MOST_ROWS && h('p.soft', `The first ${MOST_ROWS} of ${count}. Search to find the others.`)

/** The tab and search on the names page. Kept outside it, so working through a list isn't interrupted by saving. */
const namesView = { tab: '', search: '' }

/** /settings/names: the dictionary behind tags, search and shopping lists. */
export async function namesPage(root, params) {
  const { foods, tags, learned, unknown, aisles } = await api('/api/names')
  if (params.get('show') === 'check') namesView.tab = 'unknown'
  let view = namesView.tab || (state.site.to_review ? 'tags' : 'foods')
  let search = namesView.search
  const list = h('div')

  const finished = guard(async (message) => {
    toast(message)
    await loadSession() // the number of tags waiting may have changed
    reload()
  })

  const editFood = guard(async (food = { name: '', aisle: 'Produce', tag: '', aliases: [] }) => {
    const name = h('input', { value: food.name })
    const aisle = select(
      [...new Set([...aisles, 'Other'])].map((value) => [value, value]),
      food.aisle,
    )
    const tag = h('input', { value: food.tag || '', list: 'all-tags' })
    const aliases = h('textarea', { value: food.aliases.join('\n') })
    const message = await dialog(
      food.id ? capital(food.name) : 'Add a food',
      () => [
        h(
          'datalist',
          { id: 'all-tags' },
          tags.map((item) => h('option', { value: item.name })),
        ),
        field('Standard name', name),
        h('div.fields', field('Aisle', aisle), field('Tag', tag, 'Empty means a staple, tagged with its own name.')),
        field(
          'Also written as',
          aliases,
          'One on each line. Plurals and words such as organic, fresh or chopped are handled already.',
        ),
      ],
      (close) => {
        const remove = guard(async () => (await api(`/api/names/food/${food.id}`, 'DELETE'), close('Removed')))
        const save = guard(async () => {
          const spellings = aliases.value.split('\n').filter((line) => line.trim())
          await api('/api/names/food', 'POST', {
            id: food.id,
            name: name.value,
            aisle: aisle.value,
            tag: tag.value,
            aliases: spellings,
          })
          close('Saved. All recipes were updated.')
        })
        return [
          food.id && h('button.btn.danger', { type: 'button', onclick: remove }, 'Remove'),
          food.id && h('button.btn', { type: 'button', onclick: guard(() => editFoodFacts(food)) }, 'Nutrition'),
          h('button.btn.main', { type: 'button', onclick: save }, 'Save'),
        ]
      },
    )
    if (message) finished(message)
  })

  const editTag = guard(async (tag = { name: '', kind: 'other', aliases: [] }) => {
    const name = h('input', { value: tag.name })
    const kind = select(TAG_KINDS, tag.kind)
    let mergeInto = ''
    const others = tags.filter((other) => other.id !== tag.id).map((other) => [other.name, other.name])
    const message = await dialog(
      tag.id ? capital(tag.name) : 'Add a tag',
      () => [
        h('div.fields', field('Standard name', name), field('Kind', kind)),
        tag.id &&
          labelled(
            'Or merge it into another tag',
            select([['', 'Keep it separate'], ...others], '', (value) => (mergeInto = value), {
              'aria-label': 'Merge into',
            }),
            `“${tag.name}” will then always become the other tag.`,
          ),
        tag.aliases.length > 0 && h('p.help', `Also written as: ${tag.aliases.join(', ')}`),
      ],
      (close) => {
        const remove = guard(async () => (await api(`/api/names/tag/${tag.id}`, 'DELETE'), close('Removed')))
        const save = guard(async () => {
          const values = mergeInto
            ? { id: tag.id, merge_into: mergeInto }
            : { id: tag.id, name: name.value, kind: kind.value }
          await api('/api/names/tag', 'POST', values)
          close(mergeInto ? 'Merged' : 'Saved')
        })
        return [
          tag.id && h('button.btn.danger', { type: 'button', onclick: remove }, 'Remove'),
          h('button.btn.main', { type: 'button', onclick: save }, 'Save'),
        ]
      },
    )
    if (message) finished(message)
  })

  /**
   * For a food that was learned from a recipe, or a line in which none was found: say what it is the same as, or that it is
   * something new.
   */
  const explain = guard(async (item) => {
    const message = await dialog(
      `What is “${item.name}”?`,
      (close) => [
        h('p.help', `Seen as “${item.example}”`),
        suggestBox({
          placeholder: 'It’s the same as…',
          kind: 'food',
          free: false,
          onpick: guard(async (food) => {
            await api('/api/names/alias', 'POST', { text: item.name, food })
            close(`“${item.name}” now means ${food}.`)
          }),
        }),
        h('div.room-for-list'),
      ],
      (close) => {
        const addNew = () => (
          close(),
          editFood({ aisle: 'Produce', tag: item.name, aliases: [], ...item, needs_review: 0 })
        )
        const forget = guard(async () => {
          await api(`/api/names/food/${item.id}`, 'DELETE')
          close(`“${item.name}” won’t be added again.`)
        })
        const isNoFood = guard(async () => {
          await api('/api/names/not-food', 'POST', { text: item.name })
          close(`“${item.name}” won’t be listed again.`)
        })
        const isRight = guard(async () => {
          await api('/api/names/learned', 'POST', { ids: [item.id] })
          close(`“${item.name}” is a food of its own.`)
        })
        return [
          h('button.btn.danger', { type: 'button', onclick: item.id ? forget : isNoFood }, 'It isn’t a food'),
          item.id && h('button.btn', { type: 'button', onclick: isRight }, 'It’s right as it is'),
          h('button.btn', { type: 'button', onclick: addNew }, 'Add it as a new food'),
        ]
      },
    )
    if (message) finished(message)
  })

  /** Shows the names that fit what was typed into the search box. */
  function draw() {
    const matches = (item) =>
      !search || [item.name, item.tag, ...(item.aliases || [])].some((text) => text?.toLowerCase().includes(search))
    const changeButton = (run) => h('td', h('button.link', { type: 'button', onclick: run }, 'Change'))
    if (view === 'unknown') {
      const row = (item) =>
        h(
          'tr',
          h('td', h('b', item.name), h('div.help', item.example)),
          h('td', String(item.uses)),
          h('td', h('button.link', { type: 'button', onclick: () => explain(item) }, 'Choose food')),
        )
      const part = (title, help, items, ...more) =>
        items.length > 0 &&
        h(
          'div.stack.tight',
          h('h3', title),
          h('p.help', help),
          more,
          table(['Ingredient', 'Recipes', ''], items.map(row)),
        )
      const fresh = learned.filter(matches)
      const approveAll = guard(async () => {
        const text = 'They stay as they are, each under its own name. You can still change every one of them later.'
        if (!(await confirmAction(`Approve ${plural(fresh.length, 'food')}?`, text, 'Approve', false))) return
        const { approved } = await api('/api/names/learned', 'POST', { ids: fresh.map((item) => item.id) })
        finished(`${plural(approved, 'food')} approved`)
      })
      fill(
        list,
        h(
          'div.stack.loose',
          part(
            'New foods',
            'These weren’t in the list, so they were added from the recipes under their own name, and tagged with it. Set the ones that are another word for something else.',
            fresh,
            h('div', h('button.btn', { type: 'button', onclick: approveAll }, `Approve all ${fresh.length}`)),
          ),
          part('No food found', 'In these lines no food could be made out.', unknown.filter(matches)),
          !learned.length && !unknown.length && h('p.soft', 'Every ingredient is recognized.'),
        ),
      )
    } else if (view === 'tags') {
      const row = (tag) =>
        h(
          'tr',
          h('td', h('b', tag.name), ' ', tag.needs_review && h('span.chip.warn', 'New, please check')),
          h('td', tag.kind),
          h('td', String(tag.uses)),
          changeButton(() => editTag(tag)),
        )
      const newestFirst = tags.filter(matches).sort((a, b) => b.needs_review - a.needs_review)
      fill(
        list,
        table(['Tag', 'Kind', 'Recipes', ''], newestFirst.slice(0, MOST_ROWS).map(row)),
        cutOff(newestFirst.length),
      )
    } else {
      const spellings = (food) => {
        const more = food.aliases.length > 5 ? ` and ${food.aliases.length - 5} more` : ''
        return food.aliases.length > 0 && h('div.help', food.aliases.slice(0, 5).join(', '), more)
      }
      const row = (food) =>
        h(
          'tr',
          h('td', h('b', food.name), ' ', food.needs_review > 0 && h('span.chip.warn', 'New'), spellings(food)),
          h('td', food.tag || h('span.soft', 'none')),
          h('td', food.aisle),
          changeButton(() => editFood(food)),
        )
      const found = foods.filter(matches)
      fill(list, table(['Food', 'Tag', 'Aisle', ''], found.slice(0, MOST_ROWS).map(row)), cutOff(found.length))
    }
  }
  draw()
  const forget = () => {
    if (location.pathname !== '/settings/names') Object.assign(namesView, { tab: '', search: '' })
  }

  const views = [
    ['foods', 'Foods'],
    ['tags', 'Tags'],
    ['unknown', `To check (${learned.length + unknown.length})`],
  ]
  layout(
    root,
    '/settings/names',
    h(
      'section.stack',
      h(
        'p.soft.measure',
        'However a recipe spells something, it is stored under one name here. “Organic cilantro” and “coriander leaves” both become cilantro, and any cut of chicken is tagged chicken.',
      ),
      h(
        'div.row.between',
        segmented(views, view, (value) => ((view = namesView.tab = value), draw()), 'Show'),
        h(
          'div.row',
          h('button.btn', { type: 'button', onclick: () => editFood() }, 'Add a food'),
          h('button.btn', { type: 'button', onclick: () => editTag() }, 'Add a tag'),
        ),
      ),
      h('input', {
        type: 'search',
        placeholder: 'Find a name or spelling',
        'aria-label': 'Find a name or spelling',
        value: search,
        oninput: (event) => ((search = namesView.search = event.target.value.trim().toLowerCase()), draw()),
      }),
      list,
    ),
  )
  return forget
}
