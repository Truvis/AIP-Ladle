/**
 * Shopping lists and the pantry.
 *
 * A list has to work in a shop with no signal. Each list is remembered on the device, and check marks are
 * put in a queue that is sent when the connection comes back. Other people's changes arrive by asking the
 * server every few seconds; it answers "unchanged" unless the list's version number went up.
 */
import { api, saved, state } from '../api.js'
import { fill, h, icon } from '../dom.js'
import { capital, dayOf, plural, showDay } from '../format.js'
import { go } from '../router.js'
import { showAmounts } from '../units.js'
import { checkbox, chip, confirmAction, dialog, field, guard, iconButton, menu, menuItem, toast } from '../widgets.js'

const CHECK_EVERY = 4000 // milliseconds between looking for changes

/** Aisles in the order most stores are laid out. Unknown ones go last. */
const AISLES = [
  'Produce',
  'Bakery',
  'Meat & poultry',
  'Fish & seafood',
  'Dairy & eggs',
  'Pasta, rice & grains',
  'Cans & jars',
  'Oils, sauces & condiments',
  'Spices & seasonings',
  'Baking',
  'Drinks',
  'Snacks',
  'Frozen',
]
const aisleOrder = (aisle) => AISLES.indexOf(aisle) + 1 || AISLES.length + 1

/* ---------------------------------------------------------------- all lists */

/** /shopping */
export default async function listsPage(root) {
  const { lists } = await api('/api/lists')

  const create = guard(async () => {
    const name = h('input', { value: 'Shopping list' })
    let isPrivate = false
    const id = await dialog(
      'New shopping list',
      () => [field('Name', name), checkbox('Only I can see it', false, (on) => (isPrivate = on))],
      (close) =>
        h(
          'button.btn.main',
          {
            type: 'button',
            onclick: guard(async () =>
              close((await api('/api/lists', 'POST', { name: name.value, private: isPrivate })).id),
            ),
          },
          'Create list',
        ),
    )
    if (id) go(`/shopping/${id}`)
  })

  const card = (list) => {
    const left = list.total - list.done
    const status = !list.total ? 'Empty' : left ? `${left} to get` : 'All done'
    return h(
      'a.list-row',
      { href: `/shopping/${list.id}` },
      h('div.grow', h('b', list.name), h('p.help', showDay(dayOf(list.created_at)), list.private ? '. Only you' : '')),
      h('span.soft', status),
      icon('right'),
    )
  }
  const empty = h(
    'div.empty',
    icon('basket'),
    h('h2', 'No lists yet'),
    h('p', 'Select the recipes you want to make, then choose Shopping list. Matching ingredients are added together.'),
    h('a.btn.main', { href: '/' }, 'Choose recipes'),
  )
  root.classList.add('narrow')
  fill(
    root,
    h(
      'div.page-head',
      h('h1', 'Shopping'),
      h(
        'div.row',
        h('a.btn', { href: '/pantry' }, icon('jar'), 'Pantry'),
        h('button.btn.main', { type: 'button', onclick: create }, icon('plus'), 'New list'),
      ),
    ),
    lists.length ? h('div', lists.map(card)) : empty,
  )
}

/* ----------------------------------------------------------------- one list */

/** /shopping/:id */
export async function listPage(root, params, id) {
  const listKey = `list-${state.user.id}-${id}`
  const queueKey = `checks-${state.user.id}-${id}`

  /** @type {object|null} The list as last seen. */
  let list = saved.get(listKey, null)
  /** @type {Record<number, boolean>} Check marks not sent yet, by item id. */
  let queue = saved.get(queueKey, {})
  let offline = false
  let syncing = false
  let syncAgain = false

  const title = h('h1')
  const progress = h('div.progress', h('i'))
  const status = h('div')
  const body = h('div')

  const remember = () => {
    saved.set(listKey, list)
    saved.set(queueKey, queue)
  }

  /**
   * Sends waiting check marks, then fetches the list if it changed.
   * Only one runs at a time. A call that arrives meanwhile makes it run once more, so nothing is missed.
   */
  async function sync() {
    if (syncing) {
      syncAgain = true
      return
    }
    syncing = true
    try {
      do {
        syncAgain = false
        await sendQueue()
        await fetchList()
      } while (syncAgain)
    } catch (error) {
      if (!error.offline) throw error
      if (!list) throw error // never opened on this device, so there is nothing to show
      if (!offline) {
        offline = true
        draw()
      }
    } finally {
      syncing = false
    }
  }

  async function sendQueue() {
    for (const [itemId, checked] of Object.entries(queue)) {
      try {
        await api(`/api/lists/${id}/items/${itemId}`, 'PATCH', { checked })
      } catch (error) {
        if (error.offline) throw error
        // Otherwise the item was removed by someone else, so there is nothing left to mark.
      }
      if (queue[itemId] === checked) delete queue[itemId] // unless it was pressed again while sending
    }
    saved.set(queueKey, queue)
  }

  async function fetchList() {
    const answer = await api(`/api/lists/${id}${list ? `?version=${list.version}` : ''}`)
    const wasOffline = offline
    offline = false
    if (!answer.unchanged) {
      list = answer
      for (const item of list.items) if (item.id in queue) item.checked = Number(queue[item.id])
      remember()
    }
    if (!answer.unchanged || wasOffline) draw()
  }

  function check(item, on) {
    item.checked = Number(on)
    queue[item.id] = on
    remember()
    draw()
    guard(sync)()
  }

  /** Runs a change on the server, then shows the result. */
  const change = (action) => guard(async () => ((await action()) === false ? null : sync()))
  const patchList = (values) => change(() => api(`/api/lists/${id}`, 'PATCH', values))

  const editItem = (item) =>
    change(async () => {
      const before = `${showAmounts(item.amounts)} ${item.name}`.trim()
      const text = h('input', { value: before })
      const answer = await dialog(
        'Change item',
        () => field('Item', text),
        (close) => [
          h('button.btn.danger', { type: 'button', onclick: () => close('remove') }, 'Remove'),
          h('button.btn.main', { type: 'button', onclick: () => close('save') }, 'Save'),
        ],
      )
      if (answer === 'remove') return api(`/api/lists/${id}/items/${item.id}`, 'DELETE')
      const changed = text.value.trim() && text.value.trim() !== before
      if (answer === 'save' && changed) return api(`/api/lists/${id}/items/${item.id}`, 'PATCH', { text: text.value })
      return false
    })
  const rename = change(async () => {
    const name = h('input', { value: list.name })
    const ok = await dialog(
      'Rename list',
      () => field('Name', name),
      (close) => h('button.btn.main', { type: 'button', onclick: () => close(true) }, 'Save'),
    )
    return ok ? api(`/api/lists/${id}`, 'PATCH', { name: name.value }) : false
  })
  const remove = guard(async () => {
    const text = `“${list.name}” and its ${plural(list.items.length, 'item')} will be removed.`
    if (!(await confirmAction('Delete this list?', text, 'Delete'))) return
    await api(`/api/lists/${id}`, 'DELETE')
    list = null
    queue = {}
    remember()
    go('/shopping')
  })
  const addItem = change(async () => {
    const text = newItem.value.trim()
    if (!text) return false
    const answer = await api(`/api/lists/${id}/items`, 'POST', { text })
    newItem.value = ''
    newItem.focus()
    return answer
  })

  /* drawing */

  function draw() {
    const focused = document.activeElement?.closest?.('[data-item]')?.dataset.item
    const waiting = list.items.filter((item) => !item.checked)
    const done = list.items.filter((item) => item.checked)
    title.textContent = list.name
    progress.hidden = !list.items.length
    progress.firstChild.style.width = `${(100 * done.length) / (list.items.length || 1)}%`
    fill(
      status,
      offline &&
        h('p.note.warn', "You're offline. Check marks are saved on this device and will be sent when you're back."),
    )

    const row = (item) => {
      const from = item.sources.map((source) => source.title).filter(Boolean)
      return h(
        'div.item',
        { class: item.checked ? 'done' : '', 'data-item': item.id },
        h(
          'label.grow',
          h('input.round', {
            type: 'checkbox',
            checked: Boolean(item.checked),
            onchange: (event) => check(item, event.target.checked),
          }),
          h('span.grow', h('span.name', capital(item.name)), from.length > 0 && h('span.help', from.join(', '))),
          h('b.amount', showAmounts(item.amounts)),
        ),
        iconButton('edit', `Change ${item.name}`, editItem(item), 'small'),
      )
    }
    const aisles = [...new Set(waiting.map((item) => item.aisle))].sort((a, b) => aisleOrder(a) - aisleOrder(b))
    fill(
      body,
      !list.items.length &&
        h(
          'div.empty',
          icon('basket'),
          h('p', 'This list is empty. Type an item above, or add recipes from their pages.'),
        ),
      list.items.length > 0 && !waiting.length && h('p.note', 'Everything is checked off.'),
      aisles.map((aisle) =>
        h('section.aisle', h('h2', aisle), waiting.filter((item) => item.aisle === aisle).map(row)),
      ),
      done.length > 0 && h('section.aisle', h('h2', `In the basket (${done.length})`), done.map(row)),
    )
    // The rows were replaced, so put a keyboard user back on the item they were on.
    if (focused) body.querySelector(`[data-item="${focused}"] input`)?.focus()
  }

  const newItem = h('input', {
    placeholder: 'Add an item, such as 2 lb chicken',
    'aria-label': 'Add an item',
    enterkeyhint: 'done',
  })
  const actions = () => [
    menuItem('edit', 'Rename', rename),
    menuItem('check', 'Remove checked items', patchList({ clear_checked: true })),
    menuItem('copy', 'Uncheck everything', patchList({ uncheck_all: true })),
    list?.mine &&
      menuItem(
        list.private ? 'people' : 'lock',
        list.private ? 'Share with household' : 'Make private',
        patchList({ private: !list.private }),
      ),
    menuItem('print', 'Print', () => setTimeout(print, 50)),
    menuItem('trash', 'Delete list', remove, true),
  ]
  const submit = (event) => (event.preventDefault(), addItem())

  root.classList.add('narrow')
  fill(
    root,
    h(
      'div.page-head',
      h(
        'div.row',
        h('a.btn.quiet.square', { href: '/shopping', 'aria-label': 'All lists', title: 'All lists' }, icon('left')),
        title,
      ),
      menu(actions),
    ),
    progress,
    status,
    h('form.add-item.no-print', { onsubmit: submit }, newItem, h('button.btn.main', icon('plus'), 'Add')),
    body,
  )
  if (list) draw()

  const quietly = () => sync().catch(() => {}) // in the background, a failure is just tried again
  const timer = setInterval(() => document.visibilityState === 'visible' && quietly(), CHECK_EVERY)
  addEventListener('online', quietly)
  const cleanup = () => {
    clearInterval(timer)
    removeEventListener('online', quietly)
  }
  try {
    await sync()
  } catch (error) {
    cleanup()
    if (error.status === 404) saved.set(listKey, null)
    throw error
  }
  return cleanup
}

/* ------------------------------------------------------------------- pantry */

/** /pantry: things that are always in the kitchen. */
export async function pantryPage(root) {
  const box = h('div.chips')
  const input = h('input', { placeholder: 'Olive oil, salt, rice', 'aria-label': 'Add to pantry' })

  async function load() {
    const { foods } = await api('/api/pantry')
    const remove = (food) => guard(async () => (await api('/api/pantry', 'POST', { remove: food.id }), load()))
    fill(
      box,
      foods.length
        ? foods.map((food) => chip(food.name, { onremove: remove(food) }))
        : h('p.soft', 'Nothing here yet.'),
    )
  }
  const add = guard(async (event) => {
    event.preventDefault()
    const { unknown } = await api('/api/pantry', 'POST', { add: input.value })
    input.value = ''
    if (unknown.length) toast(`Not recognized: ${unknown.join(', ')}`)
    await load()
  })

  root.classList.add('narrow')
  fill(
    root,
    h('div.page-head', h('h1', 'Pantry')),
    h(
      'div.stack.loose',
      h(
        'p.soft',
        'Things you always have. They start unchecked when you make a shopping list, and count as yours in “What can I make?”',
      ),
      h('form.add-item', { onsubmit: add }, input, h('button.btn.main', icon('plus'), 'Add')),
      box,
    ),
  )
  await load()
}
