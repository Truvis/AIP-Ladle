/**
 * Shopping lists and the pantry.
 *
 * A list has to work in a shop with no signal. Each list is remembered on the device, and check marks are
 * put in a queue that is sent when the connection comes back. Other people's changes arrive by asking the
 * server every few seconds; it answers "unchanged" unless the list's version number went up.
 */
import { api, saved, state } from '../api.js'
import { fill, h, icon } from '../dom.js'
import { capital, dayOf, fromDay, plural, showDay, today } from '../format.js'
import { go } from '../router.js'
import { emailList } from '../share.js'
import { showAmount, showAmounts } from '../units.js'
import {
  checkbox,
  completing,
  confirmAction,
  dialog,
  field,
  guard,
  iconButton,
  lineSource,
  listSource,
  menu,
  menuItem,
  select,
  toast,
  toggle,
} from '../widgets.js'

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
/** Where an aisle comes on the way through the shop. Unknown ones come last. */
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

  /** Sends the ticks that were made without a connection. Each leaves the queue once the server has it. */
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

  /** Gets the list again if somebody changed it since. Ticks of ours that aren't sent yet stay on. */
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

  /** Ticks something off, or back on. It shows at once, and is sent when there is a connection. */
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
        () => [field('Item', completing(text, lineSource)), h('div.room-for-list')],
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
  const toPantry = change(async () => {
    const { added, kept } = await api(`/api/lists/${id}/to-pantry`, 'POST')
    if (!added.length && !kept.length) throw new Error('Check off what you bought first.')
    toast(
      kept.length
        ? `Still on the list: ${kept.join(', ')}. The amount can’t be added to what the pantry has.`
        : `${plural(added.length, 'thing')} put in the pantry`,
      {
        label: 'Open pantry',
        run: () => go('/pantry'),
      },
    )
    return true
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

  /** Shows the list by aisle, with what is in the cart at the end. */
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
    menuItem('jar', 'Put checked items in the pantry', toPantry),
    menuItem('check', 'Remove checked items', patchList({ clear_checked: true })),
    menuItem('copy', 'Uncheck everything', patchList({ uncheck_all: true })),
    list?.mine &&
      menuItem(
        list.private ? 'people' : 'lock',
        list.private ? 'Share with household' : 'Make private',
        patchList({ private: !list.private }),
      ),
    (state.site.mail || state.user.admin) &&
      menuItem(
        'mail',
        'Email',
        guard(() => emailList(list)),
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
    h(
      'form.add-item.no-print',
      { onsubmit: submit },
      completing(newItem, lineSource),
      h('button.btn.main', icon('plus'), 'Add'),
    ),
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

const UNIT_CHOICES = [
  ['', 'pieces'],
  ...['cup', 'tbsp', 'tsp', 'fl oz', 'pint', 'quart', 'gallon', 'ml', 'l', 'oz', 'lb', 'g', 'kg'].map((unit) => [
    unit,
    unit,
  ]),
  ...[
    'can',
    'jar',
    'package',
    'bag',
    'box',
    'bottle',
    'carton',
    'container',
    'bunch',
    'head',
    'clove',
    'stick',
    'slice',
  ].map((unit) => [unit, unit]),
]
const MEASURES = UNIT_CHOICES.filter(([unit]) => /^(|cup|tbsp|tsp|fl oz|pint|ml|l|oz|lb|g|kg|slice|clove)$/.test(unit))
const PACKAGES = ['can', 'jar', 'package', 'bag', 'box', 'bottle', 'carton', 'container']
const SOON = 7 // days before its date that a food is pointed out

/**
 * /pantry: what is in the kitchen and how much of it.
 *
 * A food without an amount is always there, such as salt. With one, shopping lists only ask for what is missing, and "I
 * made this" takes off what a recipe used.
 */
export async function pantryPage(root) {
  const box = h('div')
  const input = h('input', { placeholder: '2 lb rice, 3 cans black beans, salt', 'aria-label': 'Add to pantry' })
  const filter = h('input', {
    type: 'search',
    placeholder: 'Find in the pantry',
    'aria-label': 'Find in the pantry',
    oninput: draw,
  })
  const filterBox = h('div', { hidden: true }, filter)
  let foods = []

  /** Gets what is in the pantry and shows it. */
  async function load() {
    foods = (await api('/api/pantry')).foods
    filterBox.hidden = foods.length < 15
    draw()
  }

  /** "2 lb", "Always there" or "Ran out". */
  function amountOf(food) {
    if (food.qty === null) return 'Always in stock'
    if (!food.qty) return 'Ran out'
    if (food.unit === 'serving') return plural(food.qty, 'serving')
    return showAmount(food.qty, food.unit) || String(food.qty)
  }
  /** The line under a food: servings, size of a package, date and note. */
  function detailsOf(food) {
    const days = food.expires && Math.round((fromDay(food.expires) - fromDay(today())) / 86_400_000)
    const when = days < 0 ? 'Past its date' : days === 0 ? 'Use it today' : `Use by ${showDay(food.expires)}`
    return [
      food.servings !== null &&
        food.unit !== 'serving' &&
        `About ${plural(food.servings >= 10 ? Math.round(food.servings) : food.servings, 'serving')}`,
      food.pack_qty && `${showAmount(food.pack_qty, food.pack_unit)} in each`,
      food.note,
      food.expires && h('span', { class: days <= SOON ? 'soon' : '' }, when),
    ].filter(Boolean)
  }

  /** Shows the foods in the pantry that fit what was typed. */
  function draw() {
    const wanted = filter.value.trim().toLowerCase()
    const shown = foods.filter((food) => food.name.includes(wanted))
    const change = (food, by) =>
      guard(async () => {
        await api(`/api/pantry/${food.id}`, 'PATCH', { qty: Math.max(0, Math.round((food.qty + by) * 100) / 100) })
        await load()
      })
    const row = (food) => {
      const details = detailsOf(food)
      return h(
        'div.item.pantry-item',
        { class: food.qty === 0 ? 'out' : '' },
        h(
          'button.pantry-name',
          { type: 'button', onclick: () => edit(food) },
          h('span.name', capital(food.name)),
          details.length > 0 &&
            h(
              'span.help',
              details.map((detail, index) => [index > 0 && '. ', detail]),
            ),
        ),
        food.qty !== null && iconButton('minus', `One less ${food.name}`, change(food, -1), 'small'),
        h('b.amount', amountOf(food)),
        food.qty !== null && iconButton('plus', `One more ${food.name}`, change(food, 1), 'small'),
        iconButton('edit', `Change ${food.name}`, () => edit(food), 'small'),
      )
    }
    const aisles = [...new Set(shown.map((food) => food.aisle))].sort((a, b) => aisleOrder(a) - aisleOrder(b))
    fill(
      box,
      !foods.length &&
        h('div.empty', icon('jar'), h('p', 'Nothing here yet. Add what you have, with or without an amount.')),
      aisles.map((aisle) => h('section.aisle', h('h2', aisle), shown.filter((food) => food.aisle === aisle).map(row))),
    )
  }

  /** Everything about one food: how much there is, what a package and a serving hold, its date and a note. */
  const edit = guard(async (food) => {
    const number = (value, label, more = {}) =>
      h('input', { inputmode: 'decimal', value: value ?? '', 'aria-label': label, ...more })
    let always = food.qty === null
    const qty = number(food.qty, 'How much')
    const packQty = number(food.pack_qty, 'Size of a package')
    const servingQty = number(food.serving_qty, 'Size of a serving')
    const unit = select([...UNIT_CHOICES, ['serving', 'servings']], food.unit, update, { 'aria-label': 'Unit' })
    const packUnit = select(MEASURES, food.pack_unit || 'oz', update, { 'aria-label': 'Unit of the package' })
    const servingUnit = select(MEASURES, food.serving_unit || 'g', update, { 'aria-label': 'Unit of the serving' })
    const expires = h('input', { type: 'date', value: food.expires })
    const note = h('input', { value: food.note, placeholder: 'Top shelf' })
    const amounts = h('div.stack')
    const packField = h('div')
    /** Shows the boxes that go with the chosen unit. */
    function update() {
      const isPackage = PACKAGES.includes(unit.value)
      amounts.hidden = always
      fill(
        packField,
        isPackage && h('div.field', h('span.label', `One ${unit.value} holds`), h('div.row.two', packQty, packUnit)),
      )
    }
    fill(
      amounts,
      h('div.field', h('span.label', 'How much there is'), h('div.row.two', qty, unit)),
      packField,
      h(
        'div.field',
        h('span.label', 'One serving is'),
        h('div.row.two', servingQty, servingUnit),
        h('span.help', 'With this, the pantry can say how many servings are left.'),
      ),
    )
    update()
    const answer = await dialog(
      capital(food.name),
      () => [
        toggle(
          'Always in stock',
          'For things you never run out of, such as salt.',
          always,
          (on) => ((always = on), update()),
        ),
        amounts,
        h('div.fields', field('Use by', expires), field('Note', note)),
      ],
      (close) => [
        h('button.btn.danger', { type: 'button', onclick: () => close('remove') }, 'Remove'),
        h(
          'button.btn.main',
          {
            type: 'button',
            onclick: guard(async () => {
              const read = (box) => {
                const text = box.value.trim().replace(',', '.')
                if (!text) return null
                const value = Number(text)
                if (!(value >= 0)) throw new Error(`“${box.value}” isn’t a number.`)
                return value
              }
              await api(`/api/pantry/${food.id}`, 'PATCH', {
                qty: always ? null : (read(qty) ?? 0),
                unit: unit.value,
                pack_qty: PACKAGES.includes(unit.value) ? read(packQty) : null,
                pack_unit: packUnit.value,
                serving_qty: read(servingQty),
                serving_unit: servingUnit.value,
                expires: expires.value,
                note: note.value,
              })
              close('saved')
            }),
          },
          'Save',
        ),
      ],
    )
    if (answer === 'remove') await api('/api/pantry', 'POST', { remove: food.id })
    if (answer) await load()
  })

  const add = guard(async (event) => {
    event.preventDefault()
    if (!input.value.trim()) return
    const { unknown, added } = await api('/api/pantry', 'POST', { add: input.value })
    input.value = ''
    if (unknown.length) toast(`No food found in: ${unknown.join(', ')}`)
    else toast(`Added ${added.join(', ')}`)
    await load()
    input.focus()
  })

  root.classList.add('narrow')
  fill(
    root,
    h(
      'div.page-head',
      h(
        'div.row',
        h('a.btn.quiet.square', { href: '/shopping', 'aria-label': 'Shopping', title: 'Shopping' }, icon('left')),
        h('h1', 'Pantry'),
      ),
      h('a.btn', { href: '/?pantry=1' }, icon('pot'), 'What can I make?'),
    ),
    h(
      'div.stack.loose',
      h('p.soft', 'Shopping lists only ask for what is missing here. “I made this” takes off what a recipe used.'),
      h('form.add-item', { onsubmit: add }, completing(input, listSource), h('button.btn.main', icon('plus'), 'Add')),
      filterBox,
      box,
    ),
  )
  await load()
}
