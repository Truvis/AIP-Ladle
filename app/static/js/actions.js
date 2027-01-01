/**
 * Things you can do with one or several recipes, used from more than one page: shop, plan, mark as made,
 * collect, tag, share and delete. Each opens a dialog and resolves to something truthy if it was carried out.
 */
import { api, state } from './api.js'
import { append, fill, h, icon } from './dom.js'
import { addDays, plural, showDay, today } from './format.js'
import { go } from './router.js'
import { showAmounts } from './units.js'
import {
  checkbox,
  chip,
  confirmAction,
  copyText,
  dialog,
  field,
  guard,
  picture,
  segmented,
  select,
  stepper,
  suggestBox,
  toast,
} from './widgets.js'

export const MEALS = [
  ['breakfast', 'Breakfast'],
  ['lunch', 'Lunch'],
  ['dinner', 'Dinner'],
  ['snack', 'Snack'],
]

/**
 * Who can see a recipe, as [value, text]. Somebody in several households can choose which one, so its id is in the value.
 */
export const seenByChoices = () => {
  const { households = [] } = state.site
  const names = (home) => [`household:${home.id}`, households.length > 1 ? home.name : 'My household']
  return [['public', 'Everyone'], ['members', 'Members'], ...households.map(names), ['private', 'Only me']]
}

/** What the server takes for a value of seenByChoices(). */
export const seenByValues = (choice) => {
  const [visibility, household] = choice.split(':')
  return { visibility, ...(household && { household_id: Number(household) }) }
}

/**
 * The control for who can see a recipe: buttons, or a list when there are too many choices for that.
 * @param {string} value One of the values of seenByChoices().
 * @param {(value: string) => void} onchange
 * @param {string} label Read out by screen readers.
 * @param {Array} [more] Choices to put first.
 */
export function seenByControl(value, onchange, label, more = []) {
  const choices = [...more, ...seenByChoices()]
  return choices.length > 4
    ? select(choices, value, onchange, { 'aria-label': label })
    : segmented(choices, value, onchange, label)
}

/** The button that closes a dialog without doing anything. */
const cancelButton = (close) => h('button.btn', { type: 'button', onclick: () => close() }, 'Cancel')
/** The button a dialog is for. What goes wrong in `run` is shown as a message, and the dialog stays open. */
const mainButton = (label, run) => h('button.btn.main', { type: 'button', onclick: guard(run) }, label)

/**
 * Turns recipes into a shopping list: choose the servings, take off what you have, pick the list.
 * @param {Array<{id?: number, title: string, servings?: number, wanted?: number}>} recipes `wanted` is the
 *   number of servings to start with. The same recipe may appear twice, for example on two days of a week. Without an id
 *   it is an idea from the calendar, such as "chicken + rice".
 * @returns {Promise<number|undefined>} The id of the list.
 */
export async function shopFor(recipes) {
  const rows = recipes.map((recipe) => ({ ...recipe, amount: recipe.wanted || recipe.servings || 1 }))
  const { lists } = await api('/api/lists')
  const unfinished = lists.find((list) => list.done < list.total)

  let items = []
  let skipped = null // names left out. null until the first answer, which decides what starts unchecked
  let request = 0
  const itemBox = h('div')

  const refresh = guard(async () => {
    const mine = ++request
    const wanted = rows.map((row) => {
      if (!row.id) return { title: row.title } // an idea from the calendar, such as "chicken + rice"
      return row.servings ? { id: row.id, servings: row.amount } : { id: row.id, scale: row.amount }
    })
    const answer = await api('/api/lists/preview', 'POST', { recipes: wanted })
    if (mine !== request) return // the servings were changed again while waiting
    items = answer.items
    skipped ??= new Set(items.filter((item) => item.in_pantry).map((item) => item.name))
    drawItems()
  })

  /** What the pantry says about an item. Its amount already has that taken off. */
  function atHome(item) {
    const have = item.have && showAmounts([item.have])
    if (item.unsure) return h('span.help', `You have ${have}. Check if that is enough.`)
    if (item.in_pantry) return h('span.help', have ? `You have enough: ${have}` : 'In your pantry')
    if (item.have) return h('span.help', item.have.qty ? `On top of the ${have} you have` : 'You ran out of this')
    return null
  }

  /** Shows what would go on the list, each with a tick to leave it out. */
  function drawItems() {
    const row = (item) =>
      h(
        'label.line',
        h('input', {
          type: 'checkbox',
          checked: !skipped.has(item.name),
          onchange: (event) => (event.target.checked ? skipped.delete(item.name) : skipped.add(item.name)),
        }),
        h('span.grow', item.name, atHome(item)),
        h('b.amount', showAmounts(item.amounts)),
      )
    fill(
      itemBox,
      h('h3', 'What to buy'),
      items.map(row),
      !items.length && h('p.soft', 'These recipes have no ingredients.'),
    )
  }

  const name = h('input', { value: `Shopping for ${showDay(today(), { month: 'long', day: 'numeric' })}` })
  const nameField = field('Name', name)
  const chooseList = select(
    [['new', 'A new list'], ...lists.map((list) => [list.id, list.name])],
    unfinished ? unfinished.id : 'new',
    (choice) => (nameField.hidden = choice !== 'new'),
  )
  nameField.hidden = Boolean(unfinished)

  const servingsRow = (row) => {
    if (!row.id) return h('div.line', h('b.grow', row.title), h('span.soft', 'Idea'))
    const label = row.servings ? 'Servings' : 'Batches'
    const change = (value) => ((row.amount = value), refresh())
    return h('div.line', h('span.grow', h('b', row.title)), h('span.soft', label), stepper(row.amount, change, label))
  }

  await refresh()
  const id = await dialog(
    'Make a shopping list',
    () => [h('div', rows.map(servingsRow)), h('div.fields', field('Add to', chooseList), nameField), itemBox],
    (close) => [
      cancelButton(close),
      mainButton('Add to shopping list', async () => {
        const body = { items: items.filter((item) => !skipped.has(item.name)) }
        if (chooseList.value === 'new') body.name = name.value
        else body.list_id = Number(chooseList.value)
        const list = await api('/api/lists', 'POST', body)
        close(list.id)
      }),
    ],
    { wide: true },
  )
  if (id) toast('Added to your shopping list', { label: 'Open list', run: () => go(`/shopping/${id}`) })
  return id
}

/**
 * Puts recipes on the calendar. One recipe starts on today; several are spread one a day from tomorrow.
 * @param {Array<{id: number, title: string, servings?: number}>} recipes
 */
export async function planRecipes(recipes) {
  const first = addDays(today(), recipes.length > 1 ? 1 : 0)
  const rows = recipes.map((recipe, index) => ({ recipe, day: addDays(first, index), meal: 'dinner' }))
  const planRow = (row) =>
    h(
      'div.line.plan',
      h('b', row.recipe.title),
      h('input', {
        type: 'date',
        value: row.day,
        'aria-label': `Date for ${row.recipe.title}`,
        onchange: (event) => (row.day = event.target.value),
      }),
      select(MEALS, row.meal, (meal) => (row.meal = meal), { 'aria-label': `Meal for ${row.recipe.title}` }),
    )

  const done = await dialog(
    recipes.length > 1 ? `Plan ${recipes.length} recipes` : 'Add to calendar',
    () => [
      recipes.length > 1 && h('p.soft', 'One a day, starting tomorrow. Change any of them.'),
      h('div', rows.map(planRow)),
    ],
    (close) => [
      cancelButton(close),
      mainButton('Add to calendar', async () => {
        const entries = rows.map(({ recipe, day, meal }) => ({
          recipe_id: recipe.id,
          day,
          meal,
          servings: recipe.servings,
        }))
        await api('/api/plan', 'POST', { entries })
        close(true)
      }),
    ],
    { wide: recipes.length > 1 },
  )
  if (done) toast('Added to the calendar', { label: 'Open calendar', run: () => go(`/calendar?day=${rows[0].day}`) })
  return done
}

/** Records that a recipe was cooked. */
export async function recordMade(recipe) {
  const entry = { recipe_id: recipe.id, day: today(), meal: 'dinner', note: '', made: true, servings: recipe.servings }
  const { foods } = await api('/api/pantry')
  const hasAmounts = foods.some((food) => food.qty)
  let usePantry = hasAmounts
  const done = await dialog(
    'I made this',
    () => [
      field(
        'When',
        h('input', {
          type: 'date',
          value: entry.day,
          max: today(),
          onchange: (event) => (entry.day = event.target.value),
        }),
      ),
      segmented(MEALS, entry.meal, (meal) => (entry.meal = meal), 'Meal'),
      field(
        'Note (optional)',
        h('input', { placeholder: 'Used less salt', oninput: (event) => (entry.note = event.target.value) }),
      ),
      hasAmounts && checkbox('Take what it used from the pantry', true, (on) => (usePantry = on)),
    ],
    (close) => [
      cancelButton(close),
      mainButton('Save to calendar', async () => {
        await api('/api/plan', 'POST', { entries: [entry] })
        close(true)
      }),
    ],
  )
  if (!done) return done
  const used = usePantry ? await takeFromPantry(recipe) : []
  if (!used.length) toast('Saved to the calendar')
  return done
}

/** Takes what a recipe used off the amounts in the pantry, and offers to put it back. Returns what changed. */
async function takeFromPantry(recipe) {
  const { changes } = await api('/api/pantry/use', 'POST', { id: recipe.id, servings: recipe.servings })
  if (!changes.length) return changes
  const undo = guard(async () => {
    for (const change of changes)
      await api(`/api/pantry/${change.id}`, 'PATCH', { qty: change.before, unit: change.unit })
    toast('The pantry is as it was')
  })
  const gone = changes.filter((change) => !change.after).map((change) => change.name)
  const text = `Saved. Took ${plural(changes.length, 'thing')} from the pantry${gone.length ? `. Now out of ${gone.join(', ')}` : ''}.`
  toast(text, { label: 'Undo', run: undo })
  return changes
}

/**
 * Puts recipes in your collections. For one recipe the dialog shows which ones it is in, and a press takes it out again.
 * It stays open until "Done", so a recipe can go into several, and every change is saved as it is made.
 * @returns {Promise<boolean>} Whether anything was changed.
 */
export async function addToCollection(ids) {
  const one = ids.length === 1 ? ids[0] : null
  const list = h('div')
  const name = h('input', { placeholder: 'Name of a new collection', 'aria-label': 'New collection name' })
  let changed = false
  const whose = (collection) =>
    collection.mine
      ? (collection.shares > 0 || collection.link) &&
        h('span.help', 'Shared. Whoever it is shared with can read it there.')
      : h('span.help', `Shared by ${collection.owner}. Everybody in it can read what you add, also when it is private.`)

  /** Shows the collections, with a tick at those that have the recipe. */
  async function draw() {
    const { collections } = await api(`/api/collections${one ? `?recipe=${one}` : ''}`)
    const mine = collections.filter((collection) => collection.can_edit)
    const row = (collection) => {
      const count = h('span.soft', plural(collection.count, 'recipe'))
      const box = h('input', {
        type: 'checkbox',
        checked: Boolean(collection.has),
        onchange: guard(async () => {
          const wanted = box.checked
          try {
            await api(`/api/collections/${collection.id}`, 'PATCH', { [wanted ? 'add' : 'remove']: ids })
          } catch (error) {
            box.checked = !wanted // it wasn't saved, so show it as it is
            throw error
          }
          changed = true
          const fresh = (await api('/api/collections')).collections.find((other) => other.id === collection.id)
          count.textContent = plural(fresh.count, 'recipe')
          toast(wanted ? `Added to ${collection.name}` : `Taken out of ${collection.name}`)
        }),
      })
      return h('label.line', box, h('span.grow', h('b', collection.name), whose(collection)), count)
    }
    fill(list, mine.length ? mine.map(row) : h('p.soft', 'You have no collections yet. Make the first one here.'))
  }
  const create = guard(async (event) => {
    event.preventDefault()
    await api('/api/collections', 'POST', { name: name.value, add: ids })
    toast(`Added to ${name.value.trim()}`)
    changed = true
    name.value = ''
    await draw()
  })

  await draw()
  await dialog(
    one ? 'Collections' : `Add ${plural(ids.length, 'recipe')} to a collection`,
    () => [list, h('form.row', { onsubmit: create }, h('div.grow', name), h('button.btn', icon('plus'), 'Create'))],
    (close) => h('button.btn.main', { type: 'button', onclick: () => close() }, 'Done'),
  )
  return changed
}

/**
 * Lets somebody choose recipes from the whole library, by searching.
 * @param {string} title
 * @param {string} label What the button says, such as "Add to this collection".
 * @param {Set<number>} [without] Recipes that are there already.
 * @returns {Promise<number[]|undefined>} The ids that were chosen.
 */
export async function chooseRecipes(title, label, without = new Set()) {
  const chosen = new Map()
  const list = h('div.choose')
  const button = h('button.btn.main', { type: 'button', disabled: true }, label)
  const search = h('input', { type: 'search', placeholder: 'Search your recipes', 'aria-label': 'Search recipes' })
  let request = 0
  const load = guard(async () => {
    const mine = ++request
    const answer = await api(`/api/recipes?limit=60&sort=title&q=${encodeURIComponent(search.value.trim())}`)
    if (mine !== request) return
    const row = (recipe) =>
      h(
        'label.line',
        h('input', {
          type: 'checkbox',
          checked: chosen.has(recipe.id),
          onchange: (event) => {
            if (event.target.checked) chosen.set(recipe.id, recipe)
            else chosen.delete(recipe.id)
            button.disabled = !chosen.size
            button.textContent = chosen.size ? `${label} (${chosen.size})` : label
          },
        }),
        picture(recipe),
        h('span.grow', recipe.title),
      )
    const others = answer.recipes.filter((recipe) => !without.has(recipe.id))
    fill(
      list,
      others.map(row),
      !others.length && h('p.soft', 'No recipes match.'),
      answer.total > answer.recipes.length && h('p.help', `Showing 60 of ${answer.total}. Search to find the others.`),
    )
  })
  let typing
  search.addEventListener('input', () => {
    clearTimeout(typing)
    typing = setTimeout(load, 200)
  })
  await load()
  return dialog(
    title,
    () => [search, list],
    (close) => {
      button.addEventListener('click', () => close([...chosen.keys()]))
      return [cancelButton(close), button]
    },
  )
}

/** Adds one tag to several recipes. */
export async function tagRecipes(ids) {
  const answer = await dialog(`Tag ${plural(ids.length, 'recipe')}`, (close) =>
    h(
      'div.room-for-list',
      suggestBox({
        placeholder: 'Type a tag',
        onpick: guard(async (tag) => close(await api('/api/recipes/bulk', 'POST', { ids, tag }))),
      }),
    ),
  )
  if (answer) toast(answer.notes[0] || 'Tag added')
  return answer
}

/** Changes who can see several recipes. */
export async function changeVisibility(ids) {
  let choice = 'private'
  const done = await dialog(
    'Who can see these?',
    () => seenByControl(choice, (value) => (choice = value), 'Who can see these'),
    (close) => [
      cancelButton(close),
      mainButton('Save', async () => {
        await api('/api/recipes/bulk', 'POST', { ids, ...seenByValues(choice) })
        close(true)
      }),
    ],
  )
  if (done) toast('Saved')
  return done
}

/** Deletes several recipes after asking. */
export async function deleteRecipes(ids) {
  const sure = await confirmAction(
    `Delete ${plural(ids.length, 'recipe')}?`,
    "This can't be undone, except from a backup.",
    'Delete',
  )
  if (!sure) return false
  await api('/api/recipes/bulk', 'POST', { ids, delete: true })
  toast('Deleted')
  return true
}

/** Switches a recipe's secret link on or off. */
export function shareRecipe(recipe) {
  return dialog('Share a link', () => {
    const box = h('div.stack')
    const turn = (on) =>
      guard(async () => {
        const answer = await api(`/api/recipes/${recipe.id}/share`, 'POST', { on })
        recipe.share_token = answer.token
        draw()
      })
    /** Shows the secret link, or the button that makes one. */
    function draw() {
      const address = `${location.origin}/shared/${recipe.share_token}`
      fill(
        box,
        h('p', 'Anyone with the link can read this recipe without signing in, even if it is private.'),
        recipe.share_token
          ? [
              h('input', { value: address, readonly: true, 'aria-label': 'Link' }),
              h(
                'div.row',
                h('button.btn.main', { type: 'button', onclick: () => copyText(address) }, icon('copy'), 'Copy link'),
                h('button.btn.danger', { type: 'button', onclick: turn(false) }, 'Switch off this link'),
              ),
            ]
          : h('div', h('button.btn.main', { type: 'button', onclick: turn(true) }, icon('link'), 'Create link')),
      )
    }
    draw()
    return box
  })
}

/**
 * A list of tags or ingredients that can be added to and taken from.
 *
 * For tags, each word is checked with the server first, so what appears is already the standard name.
 *
 * @param {string[]} names Changed in place.
 * @param {{onchange?: Function, placeholder: string, kind?: 'tag'|'ingredient'}} options
 */
export function nameList(names, { onchange = () => {}, placeholder, kind = 'tag' }) {
  const chips = h('div.chips')
  const hint = h('div.help')

  const draw = () => {
    const remove = (name) => () => (names.splice(names.indexOf(name), 1), draw(), onchange())
    fill(
      chips,
      names.map((name) => chip(name, { onremove: remove(name) })),
    )
  }
  const add = (name) => {
    if (!names.includes(name)) names.push(name)
    fill(hint)
    draw()
    onchange()
  }

  const onpick = guard(async (typed) => {
    if (kind !== 'tag') return add(typed)
    const answer = await api('/api/tags/check', 'POST', { text: typed })
    if (answer.tag) {
      add(answer.tag)
      if (answer.tag !== typed.toLowerCase()) fill(hint, `“${typed}” is kept as “${answer.tag}”.`)
      return
    }
    const newName = typed.toLowerCase()
    fill(
      hint,
      h(
        'div.row',
        answer.suggestions.length ? 'Did you mean' : `“${typed}” isn't a tag yet.`,
        answer.suggestions.map((name) => h('button.chip', { type: 'button', onclick: () => add(name) }, name)),
        answer.can_create && h('button.link', { type: 'button', onclick: () => add(newName) }, `Create “${newName}”`),
      ),
    )
  })

  draw()
  return append(h('div.stack.tight'), [chips, suggestBox({ placeholder, kind, onpick }), hint])
}

/** The filter "what can I make?": asks what is in the kitchen. Resolves to {have, pantry} or undefined. */
export async function askWhatIsThere(current) {
  const have = [...current]
  const { foods } = await api('/api/pantry')
  let usePantry = foods.length > 0
  const ok = await dialog(
    'What can I make?',
    () => [
      h(
        'p.soft',
        'List what you have. Recipes that need the fewest extra things come first. Staples such as salt and oil are assumed.',
      ),
      nameList(have, { placeholder: 'Chicken, rice, cilantro', kind: 'ingredient' }),
      usePantry && checkbox(`Include ${plural(foods.length, 'thing')} from my pantry`, true, (on) => (usePantry = on)),
      h('div.room-for-list'),
    ],
    (close) => [
      cancelButton(close),
      mainButton('Find recipes', () => {
        if (!have.length && !usePantry) throw new Error('Add at least one thing you have.')
        close(true)
      }),
    ],
  )
  return ok && { have, pantry: usePantry }
}

/** Marks or unmarks a favorite, and updates the button that was pressed. */
export const favoriteButton = (recipe, className) => {
  const button = h('button', {
    type: 'button',
    class: className,
    onclick: guard(async (event) => {
      event.preventDefault()
      const on = !recipe.favorite
      await api(`/api/recipes/${recipe.id}/favorite`, 'POST', { on })
      recipe.favorite = on
      draw()
    }),
  })
  const draw = () => {
    button.setAttribute('aria-pressed', String(Boolean(recipe.favorite)))
    button.setAttribute('aria-label', `Favorite ${recipe.title}`)
    button.title = recipe.favorite ? 'Remove from favorites' : 'Add to favorites'
    fill(button, icon('heart', recipe.favorite))
  }
  draw()
  return button
}

/** Recipes chosen in the list, as an array. */
export const selectedRecipes = () => [...state.selected.values()]
